#!/usr/bin/env python3
"""Synthetic robustness check for 2027 CAD landmark PnP; never uses field photos."""
import argparse
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
import open3d as o3d
import yaml

from tool import ROOT
from experiments.projection.cad.cad_synthetic_projection import pose_to_cv
from tool.calibration.intrinsics.intrinsic_core import Dataset, load_settings
from tool.map_processing.mesh.simplify_2027_radar_mesh import digest, read_glb

SESSION = ROOT / 'tool/data/intrinsics/20261119T092303Z-c2e877ea'
MODEL = ROOT / 'tool/data/map2027/radar-lite-v3/radar-review.glb'
MANIFEST = ROOT / 'docs/2027-adaptation/radar-lite-v3/manifest.json'
POINTS = ROOT / 'docs/2027-adaptation/map2027-selected-points-v1'
POSES = ROOT / 'experiments/projection/cad/cad_synthetic_camera_2027.yaml'


def load_intrinsics():
    session = json.loads((SESSION / 'session.json').read_text())
    settings = load_settings(SESSION / 'settings.yaml')
    if hashlib.sha256(settings.text.encode()).hexdigest() != session['config_sha256']:
        raise ValueError('Saved chessboard settings do not match session hash')
    dataset = Dataset(settings)
    dataset.path = SESSION
    dataset.metadata = session['metadata']
    dataset.views = []
    for view in session['views']:
        image = SESSION / view['file']
        if not image.is_file() or digest(image) != view['sha256']:
            raise ValueError(f"Missing or modified intrinsic source image: {view['file']}")
        dataset.views.append({**view, 'corners': np.asarray(view['corners'], np.float32).reshape(-1, 1, 2)})
    result = dataset.solve()
    return session, settings, dataset, result


def verify_points_on_model(leaves, point_sets):
    parts_by_id = {int(path[-1].split('_', 1)[0]): parts for path, parts in leaves}
    distances = []
    point_component_ids = set()
    for side, data in point_sets.items():
        for point in data['point_details']:
            component_id = point['component_id']
            point_component_ids.add(component_id)
            if component_id not in parts_by_id:
                raise ValueError(f"{side} {point['id']} component {component_id} is absent from v3")
            parts = parts_by_id[component_id]
            vertices, faces, offset = [], [], 0
            for xyz, triangles, _ in parts:
                vertices.append(xyz)
                faces.append(triangles + offset)
                offset += len(xyz)
            mesh = o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector(np.vstack(vertices)),
                                             o3d.utility.Vector3iVector(np.vstack(faces)))
            scene = o3d.t.geometry.RaycastingScene(nthreads=1)
            scene.add_triangles(o3d.t.geometry.TriangleMesh.from_legacy(mesh))
            x, y, z = point['cad_xyz_mm']
            gltf_m = np.asarray([x, z, -y], dtype=np.float32).reshape(1, 3) / 1000
            distance_mm = float(scene.compute_distance(o3d.core.Tensor(gltf_m)).numpy()[0] * 1000)
            distances.append({'side': side, 'id': point['id'], 'component_id': component_id,
                              'point_to_component_surface_mm': distance_mm})
    return point_component_ids, distances


def summarize(values):
    a = np.asarray(values, dtype=float)
    return {'median': float(np.median(a)), 'p95': float(np.percentile(a, 95)),
            'maximum': float(np.max(a))}


def run_trial(object_points, image_points, fit_indices, check_indices, K, D,
              true_R, true_t, rng, noise_sigma_px):
    observed = image_points + rng.normal(0, noise_sigma_px, image_points.shape)
    outlier_index = int(rng.choice(fit_indices))
    observed[outlier_index] += rng.uniform(-80, 80, size=2)
    success, rvec, tvec, inliers = cv2.solvePnPRansac(
        object_points[fit_indices], observed[fit_indices], K, D,
        iterationsCount=2000, reprojectionError=3.0, confidence=0.999,
        flags=cv2.SOLVEPNP_EPNP)
    if not success or inliers is None or len(inliers) < 6:
        return {'success': False, 'inliers': 0}
    inlier_indices = fit_indices[inliers.reshape(-1)]
    rvec, tvec = cv2.solvePnPRefineLM(object_points[inlier_indices], observed[inlier_indices],
                                     K, D, rvec, tvec)
    estimate_R, _ = cv2.Rodrigues(rvec)
    delta_R = estimate_R @ true_R.T
    rotation_error_deg = float(np.degrees(np.arccos(np.clip((np.trace(delta_R) - 1) / 2, -1, 1))))
    camera_estimate = -estimate_R.T @ tvec.reshape(3)
    camera_truth = -true_R.T @ true_t.reshape(3)
    camera_center_error_mm = float(np.linalg.norm(camera_estimate - camera_truth))
    projected = cv2.projectPoints(object_points[check_indices], rvec, tvec, K, D)[0].reshape(-1, 2)
    residuals = np.linalg.norm(projected - observed[check_indices], axis=1)
    return {'success': True, 'inliers': int(len(inliers)),
            'camera_center_error_mm': camera_center_error_mm,
            'rotation_error_deg': rotation_error_deg,
            'heldout_rms_px': float(np.sqrt(np.mean(residuals ** 2))),
            'heldout_max_px': float(residuals.max())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trials', type=int, default=100)
    parser.add_argument('--output', type=Path,
                        default=ROOT / 'tool/data/map2027/pnp-synthetic-test.json')
    args = parser.parse_args()
    if args.trials < 1 or args.output.exists():
        raise ValueError('Use positive --trials and a new output path')
    manifest = json.loads(MANIFEST.read_text())
    if digest(MODEL) != manifest['files']['radar-review.glb']['sha256']:
        raise ValueError('v3 model hash differs from archived manifest')
    leaves = read_glb(MODEL)
    point_sets = {side: json.loads((POINTS / f'points_{side}.json').read_text()) for side in 'BR'}
    landmark_ids, point_surface = verify_points_on_model(leaves, point_sets)
    if set(manifest['landmark_components_retained']) != landmark_ids:
        raise ValueError('v3 manifest landmark component set differs from point archives')
    session, settings, intrinsic_dataset, intrinsic_result = load_intrinsics()
    K, D = intrinsic_result['matrix'], intrinsic_result['distortion']
    image_size = session['metadata']['image_size']
    pose_document = yaml.safe_load(POSES.read_text())
    rng_seed = 20261209
    scenarios = []
    for side in 'BR':
        object_points = np.asarray([p['cad_xyz_mm'] for p in point_sets[side]['point_details']], dtype=np.float64)
        pose = pose_document['sides'][side]
        true_R, true_rvec, true_t = pose_to_cv(pose['camera_position_cad_mm'],
                                               pose['target_cad_mm'], pose['view_up_cad'])
        image_points = cv2.projectPoints(object_points, true_rvec, true_t, K, D)[0].reshape(-1, 2)
        width, height = image_size
        in_frame = ((image_points[:, 0] >= 0) & (image_points[:, 0] < width)
                    & (image_points[:, 1] >= 0) & (image_points[:, 1] < height))
        if not in_frame.all():
            raise ValueError(f'{side} has out-of-frame synthetic landmarks')
        # Reserve four spatially distributed points; solve with the other eight.
        check_indices = np.asarray([0, 3, 6, 9], dtype=np.int64)
        fit_indices = np.asarray([i for i in range(len(object_points)) if i not in check_indices], dtype=np.int64)
        for sigma in (0.5, 1.0):
            rows = []
            for trial in range(args.trials):
                trial_seed = rng_seed + (0 if side == 'B' else 100000) + int(sigma * 10) * 1000 + trial
                rng = np.random.default_rng(trial_seed)
                cv2.setRNGSeed(trial_seed)
                rows.append(run_trial(object_points, image_points, fit_indices, check_indices,
                                      K, D, true_R, true_t, rng, sigma))
            successful = [row for row in rows if row['success']]
            if len(successful) != args.trials:
                raise RuntimeError(f'{side} sigma={sigma}: only {len(successful)}/{args.trials} PnP runs succeeded')
            scenarios.append({'side': side, 'pixel_noise_sigma': sigma,
                              'fit_points': len(fit_indices), 'independent_check_points': len(check_indices),
                              'injected_fit_outliers_per_trial': 1, 'trials': args.trials,
                              'success_rate': len(successful) / args.trials,
                              'ransac_inlier_count': summarize([r['inliers'] for r in successful]),
                              'camera_center_error_mm': summarize([r['camera_center_error_mm'] for r in successful]),
                              'rotation_error_deg': summarize([r['rotation_error_deg'] for r in successful]),
                              'heldout_rms_px': summarize([r['heldout_rms_px'] for r in successful]),
                              'heldout_max_px': summarize([r['heldout_max_px'] for r in successful])})
    report = {'schema': 'ysu.radar.synthetic_landmark_pnp.v1', 'synthetic_only': True,
              'model_sha256': digest(MODEL),
              'point_archives_sha256': {side: digest(POINTS / f'points_{side}.json') for side in 'BR'},
              'intrinsic_dataset': {'session_path': str(SESSION.relative_to(ROOT)),
                                    'session_sha256': digest(SESSION / 'session.json'),
                                    'settings_sha256': digest(SESSION / 'settings.yaml'),
                                    'accepted_views': len(session['views']), 'source_image_integrity': 'all hash checks passed',
                                    'rms_px': intrinsic_result['rms_px'],
                                    'max_per_view_rms_px': float(np.max(intrinsic_result['per_view_rms_px'])),
                                    'coverage_percent': __import__('intrinsic_core').coverage(
                                        intrinsic_dataset.views, settings),
                                    'warnings': intrinsic_result['warnings']},
              'camera_profile': {'sdk_product': session['metadata']['device']['product_name'],
                                 'serial': session['metadata']['device']['serial'],
                                 'lens_recorded': bool(session['metadata'].get('lens')),
                                 'focus_recorded': bool(session['metadata'].get('focus'))},
              'software': {'opencv': cv2.__version__, 'open3d': o3d.__version__},
              'landmarks': {'count': len(point_surface), 'components': sorted(landmark_ids),
                            'max_point_to_component_surface_mm': max(
                                p['point_to_component_surface_mm'] for p in point_surface),
                            'removed_components_absent_from_landmarks': sorted({7, 8, 54, 55, 62, 63} - landmark_ids)},
              'synthetic_camera_fixture_sha256': digest(POSES),
              'test_setup': {'image_size_px': image_size, 'seed': rng_seed,
                             'outlier_method': 'one fit point displaced uniformly by ±80 px per trial',
                             'ransac': {'method': 'EPNP', 'iterations': 2000,
                                        'reprojection_threshold_px': 3.0, 'confidence': 0.999},
                             'refinement': 'solvePnPRefineLM', 'heldout_ids': ['L1-1', 'L1-4', 'L2-1', 'L2-4'],
                             'notes': ['Synthetic pixels are projected from known CAD poses using the same K/D under test',
                                       'This tests numerical recovery, not image clicking, visibility in the real venue, or field accuracy']},
              'scenarios': scenarios,
              'limitations': ['No real 2027 arena image was available',
                              'Synthetic camera poses are software fixtures, not measured installations',
                              'K/D was recomputed from the saved 40-view session in memory and not exported',
                              'Lens/focus are not recorded; physical intrinsic validation remains open']}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'output': str(args.output), 'scenarios': scenarios,
                      'landmark_max_surface_distance_mm': report['landmarks']['max_point_to_component_surface_mm']},
                     ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
