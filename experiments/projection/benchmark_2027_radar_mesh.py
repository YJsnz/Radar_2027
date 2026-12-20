#!/usr/bin/env python3
"""CPU Open3D raycast benchmark with synthetic camera rays, no live hardware."""
import argparse
import gc
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import time

import cv2
import numpy as np

from experiments.projection.cad.cad_synthetic_projection import pose_to_cv
from tool.map_processing.mesh.simplify_2027_radar_mesh import digest, read_glb
from tool import ROOT

LITE = ROOT / 'tool/data/map2027/radar-lite-v1-verified'


def stats(values):
    values = np.asarray(values, dtype=float)
    return {'median_ms': float(np.median(values)), 'p95_ms': float(np.percentile(values, 95)),
            'mean_ms': float(values.mean()), 'max_ms': float(values.max())}


def worker(name, lite_dir=LITE, ply_name='radar-terrain-cad-mm.ply'):
    import open3d as o3d
    import yaml
    source = ROOT / 'tool/data/map2027/field.glb' if name == 'full_glb' else lite_dir / (
        'radar-review.glb' if name == 'lite_glb' else ply_name)
    start = time.perf_counter()
    if name.endswith('glb'):
        leaves = read_glb(source)
        vertices, triangles, offset = [], [], 0
        for _, parts in leaves:
            for xyz, faces, _ in parts:
                vertices.append(np.column_stack((xyz[:, 0], -xyz[:, 2], xyz[:, 1])) * 1000)
                triangles.append(faces + offset)
                offset += len(xyz)
        xyz = np.vstack(vertices).astype(np.float32)
        faces = np.vstack(triangles).astype(np.uint32)
        del leaves, vertices, triangles
    else:
        mesh = o3d.io.read_triangle_mesh(str(source))
        xyz = np.asarray(mesh.vertices).astype(np.float32)
        faces = np.asarray(mesh.triangles).astype(np.uint32)
        del mesh
    load_seconds = time.perf_counter() - start
    gc.collect()
    start = time.perf_counter()
    scene = o3d.t.geometry.RaycastingScene(nthreads=1)
    scene.add_triangles(o3d.core.Tensor(xyz), o3d.core.Tensor(faces))
    add_seconds = time.perf_counter() - start
    triangle_count = len(faces)
    del xyz, faces
    # Reuse the archived candidate K/D only to generate representative synthetic
    # input rays; this is not an attempt to restore a missing calibration archive.
    intr = json.loads((ROOT / 'tool/data/cad_synthetic_projection/report.json').read_text())['intrinsics']
    K = np.array(intr['camera_matrix'])
    D = np.array(intr['distortion_coefficients'])
    pose = yaml.safe_load((ROOT / 'experiments/projection/cad/cad_synthetic_camera_2027.yaml').read_text())['sides']['B']
    rotation, _, translation = pose_to_cv(pose['camera_position_cad_mm'], pose['target_cad_mm'], pose['view_up_cad'])
    origin = -rotation.T @ translation.reshape(3)
    rng = np.random.default_rng(20261206)
    pixels = np.column_stack((rng.uniform(0, 1280, 4096), rng.uniform(0, 1024, 4096))).astype(np.float64)

    def rays_for(points):
        camera_dirs = cv2.undistortPoints(points.reshape(-1, 1, 2), K, D).reshape(-1, 2)
        directions = np.column_stack((camera_dirs, np.ones(len(points)))) @ rotation
        directions /= np.linalg.norm(directions, axis=1, keepdims=True)
        return np.column_stack((np.broadcast_to(origin, directions.shape), directions)).astype(np.float32)

    rays = rays_for(pixels)
    tensor = o3d.core.Tensor(rays)
    start = time.perf_counter()
    hits = scene.cast_rays(tensor, nthreads=1)['t_hit'].numpy()
    first_seconds = time.perf_counter() - start
    hit_fraction = float(np.isfinite(hits).mean())
    results = {}
    for batch in [1, 8, 32, 256, 4096]:
        tensor = o3d.core.Tensor(rays[:batch])
        for _ in range(20):
            scene.cast_rays(tensor, nthreads=1)['t_hit'].numpy()
        kernel, pipeline = [], []
        iterations = 1000 if batch == 1 else 200
        offsets = [(index * 37) % (len(pixels) - batch + 1) for index in range(iterations)]
        tensor_pool = {offset: o3d.core.Tensor(rays[offset:offset + batch]) for offset in set(offsets)}
        for offset in offsets:
            tensor = tensor_pool[offset]
            started = time.perf_counter_ns()
            scene.cast_rays(tensor, nthreads=1)['t_hit'].numpy()
            kernel.append((time.perf_counter_ns() - started) / 1e6)
            started = time.perf_counter_ns()
            batch_rays = rays_for(pixels[offset:offset + batch])
            distance = scene.cast_rays(o3d.core.Tensor(batch_rays), nthreads=1)['t_hit'].numpy()
            valid = np.isfinite(distance)
            points = batch_rays[valid, :3] + distance[valid, None] * batch_rays[valid, 3:]
            if not np.isfinite(points).all():
                raise ValueError('Non-finite valid intersection')
            pipeline.append((time.perf_counter_ns() - started) / 1e6)
        results[str(batch)] = {'iterations': iterations, 'cast_only': stats(kernel), 'pixel_to_xyz': stats(pipeline)}
    return {'model': name, 'source_bytes': source.stat().st_size, 'triangles': triangle_count,
            'load_and_prepare_seconds': load_seconds, 'scene_add_seconds': add_seconds,
            'first_cast_4096_seconds': first_seconds, 'peak_process_rss_mib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
            'synthetic_hit_fraction': hit_fraction, 'distortion_values': D.ravel().tolist(),
            'batches': results, 'open3d_version': o3d.__version__, 'opencv_version': cv2.__version__}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', choices=['full_glb', 'lite_glb', 'lite_ply'])
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--lite-dir', type=Path, default=LITE)
    parser.add_argument('--ply-name', default='radar-terrain-cad-mm.ply')
    parser.add_argument('--output', type=Path, default=ROOT / 'tool/data/map2027/radar-lite-benchmark.json')
    args = parser.parse_args()
    args.lite_dir = args.lite_dir.resolve()
    if args.worker:
        print(json.dumps(worker(args.worker, args.lite_dir, args.ply_name)))
        return
    if args.rounds < 1 or args.output.exists():
        raise ValueError('Use positive rounds and a new output filename')
    manifest = json.loads((args.lite_dir / 'manifest.json').read_text())
    full_manifest = json.loads((ROOT / 'docs/2027-adaptation/radar-lite-v1/manifest.json').read_text())
    paths = [ROOT / 'tool/data/map2027/field.glb', args.lite_dir / 'radar-review.glb', args.lite_dir / args.ply_name]
    expected = [full_manifest['source_glb_sha256']] + [manifest['files'][p.name]['sha256'] for p in paths[1:]]
    if any(digest(p) != h for p, h in zip(paths, expected)):
        raise ValueError('Benchmark model hash mismatch')
    env = dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1')
    results = []
    for round_index in range(args.rounds):
        for model in ['full_glb', 'lite_glb', 'lite_ply']:
            process = subprocess.run([sys.executable, '-m', 'experiments.projection.benchmark_2027_radar_mesh',
                                      '--worker', model,
                                      '--lite-dir', str(args.lite_dir), '--ply-name', args.ply_name],
                                     env=env, capture_output=True, text=True, check=True)
            result = json.loads(process.stdout)
            result['round'] = round_index + 1
            results.append(result)
            print(model, 'round', round_index + 1, 'single pipeline median ms', result['batches']['1']['pixel_to_xyz']['median_ms'], flush=True)
    report = {'schema': 'ysu.radar.mesh_benchmark.v1', 'synthetic_only': True,
              'cpu': next(line.split(':', 1)[1].strip() for line in Path('/proc/cpuinfo').read_text().splitlines() if line.startswith('model name')),
              'query_threads': 1, 'rounds': args.rounds, 'source_sha256': dict(zip([str(p.relative_to(ROOT)) for p in paths], expected)),
              'scope': 'fresh subprocess per model/round; load includes coordinate conversion; lazy BVH build included in first cast; 20 warmups per batch; measured batches cycle through 4096 seeded pixels with stride 37; synchronous CPU results; no detection, camera, map conversion or GUI',
              'limitations': 'warm filesystem cache; independent model ordering fixed; hit rates differ after removing geometry; RSS includes Python/OpenCV/Open3D; 4096-ray batch repeats the complete pool; no live accuracy or sustained FPS claim',
              'runs': results}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
