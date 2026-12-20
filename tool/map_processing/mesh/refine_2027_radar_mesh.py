#!/usr/bin/env python3
"""Conservatively reduce resource-area meshes without touching terrain/landmarks."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import open3d as o3d

from .simplify_2027_radar_mesh import digest, export_glb, read_glb, render_comparison
from tool import ROOT

# Only the four costly resource parts; every other component stays byte-value exact.
EDITABLE = {54, 55, 62, 63}


def reduce_part(xyz, faces, maximum_error):
    # Local millimetres avoid poorly conditioned quadrics in world-space metres.
    center = xyz.mean(axis=0)
    mesh = o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector((xyz - center) * 1000),
                                   o3d.utility.Vector3iVector(faces))
    mesh.remove_duplicated_vertices()
    mesh.remove_duplicated_triangles()
    mesh.remove_unreferenced_vertices()
    reduced = mesh.simplify_quadric_decimation(
        max(12, int(len(faces) * 0.01)), maximum_error=maximum_error, boundary_weight=100)
    return (np.asarray(reduced.vertices) / 1000 + center,
            np.asarray(reduced.triangles).copy())


def sampled_distance_mm(source_xyz, source_faces, target_xyz, target_faces):
    mesh = o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector(target_xyz),
                                   o3d.utility.Vector3iVector(target_faces))
    scene = o3d.t.geometry.RaycastingScene(nthreads=1)
    scene.add_triangles(o3d.t.geometry.TriangleMesh.from_legacy(mesh))
    samples = np.vstack((source_xyz, source_xyz[source_faces].mean(axis=1)))
    distances = scene.compute_distance(o3d.core.Tensor(samples.astype(np.float32)), nthreads=1).numpy()
    return float(distances.max() * 1000)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path,
                        default=ROOT / 'tool/data/map2027/radar-lite-v1-verified/radar-review.glb')
    parser.add_argument('--output', type=Path, default=ROOT / 'tool/data/map2027/radar-lite-v2')
    parser.add_argument('--preview', action='store_true')
    args = parser.parse_args()
    expected = json.loads((ROOT / 'docs/2027-adaptation/radar-lite-v1/manifest.json').read_text())
    if digest(args.source) != expected['files']['radar-review.glb']['sha256']:
        raise ValueError('Source differs from archived v1 GLB')
    if args.output.exists():
        raise ValueError('Output exists; choose a new versioned directory')
    landmark_ids = set()
    for side in 'BR':
        archive = json.loads((ROOT / f'docs/2027-adaptation/map2027-selected-points-v1/points_{side}.json').read_text())
        landmark_ids.update(p['component_id'] for p in archive['point_details'])
    if EDITABLE & landmark_ids:
        raise ValueError('Editable parts overlap landmark components')
    leaves, rows = [], []
    for path, parts in read_glb(args.source):
        component_id = int(path[-1].split('_', 1)[0])
        reduced = []
        for index, (xyz, faces, color) in enumerate(parts):
            new_xyz, new_faces = xyz, faces
            errors = [0.0, 0.0]
            accepted = False
            if component_id in EDITABLE:
                for maximum_error in (1.0, 0.1, 0.01):
                    candidate_xyz, candidate_faces = reduce_part(xyz, faces, maximum_error)
                    errors = [sampled_distance_mm(xyz, faces, candidate_xyz, candidate_faces),
                              sampled_distance_mm(candidate_xyz, candidate_faces, xyz, faces)]
                    # Finite sampling is not a continuous surface-error proof.
                    if max(errors) <= 1.0 and len(candidate_faces) < len(faces):
                        new_xyz, new_faces = candidate_xyz, candidate_faces
                        accepted = True
                        break
            reduced.append((new_xyz, new_faces, color))
            rows.append({'component_id': component_id, 'primitive': index,
                         'before': len(faces), 'after': len(new_faces),
                         'decimated': accepted, 'candidate_bidirectional_sample_max_mm': errors})
        leaves.append((component_id, path[-1].split('_', 1)[1], reduced))
    args.output.mkdir(parents=True)
    export_glb(args.output / 'radar-review.glb', leaves)
    # Check unchanged component topology and world coordinates after serialization.
    reopened = read_glb(args.output / 'radar-review.glb')
    original = read_glb(args.source)
    for (old_path, old_parts), (new_path, new_parts) in zip(original, reopened):
        if old_path != new_path or len(old_parts) != len(new_parts):
            raise ValueError('Assembly changed')
        if int(old_path[-1].split('_', 1)[0]) not in EDITABLE:
            for (xyz, faces, color), (new_xyz, new_faces, new_color) in zip(old_parts, new_parts):
                if not (np.array_equal(xyz, new_xyz) and np.array_equal(faces, new_faces) and color == new_color):
                    raise ValueError('Protected geometry changed')
    subprocess.run([sys.executable, '-m', 'tool.map_processing.mesh.export_2027_colored_ply',
                    '--source', str(args.output / 'radar-review.glb'),
                    '--output', str(args.output / 'radar-review-cad-mm-colored.ply')], check=True)
    if args.preview:
        render_comparison(args.source, args.output)
    report = {'schema': 'ysu.radar.resource_decimation.v1', 'source_sha256': digest(args.source),
              'editable_component_ids': sorted(EDITABLE), 'landmark_component_ids': sorted(landmark_ids),
              'other_components_unchanged': True, 'units': 'glTF metres, CAD mapping unchanged',
              'before_triangles': sum(r['before'] for r in rows),
              'after_triangles': sum(r['after'] for r in rows),
              'limitations': ['Only resource parts decimated; terrain and landmark components unchanged',
                              'Vertex/centroid distances are sampled checks, not continuous error proof',
                              'No field accuracy acceptance or production switch'],
              'primitives': rows,
              'files': {p.name: {'bytes': p.stat().st_size, 'sha256': digest(p)}
                        for p in args.output.iterdir() if p.is_file()}}
    (args.output / 'manifest.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({k: v for k, v in report.items() if k not in ['primitives', 'files']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
