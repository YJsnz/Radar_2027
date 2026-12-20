#!/usr/bin/env python3
"""Remove user-selected floating parts and side assemblies from radar mesh v2."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import numpy as np

from .simplify_2027_radar_mesh import digest, export_glb, read_glb, render_comparison
from tool import ROOT

REMOVED = {7, 8, 54, 55, 62, 63}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path,
                        default=ROOT / 'tool/data/map2027/radar-lite-v2-delivery/radar-review.glb')
    parser.add_argument('--output', type=Path, default=ROOT / 'tool/data/map2027/radar-lite-v3')
    parser.add_argument('--preview', action='store_true')
    args = parser.parse_args()
    archive = json.loads((ROOT / 'docs/2027-adaptation/radar-lite-v2/manifest.json').read_text())
    if digest(args.source) != archive['files']['radar-review.glb']['sha256']:
        raise ValueError('Source differs from archived v2 model')
    if args.output.exists():
        raise ValueError('Output exists; choose a new versioned directory')
    landmark_ids = set()
    for side in 'BR':
        points = json.loads((ROOT / f'docs/2027-adaptation/map2027-selected-points-v1/points_{side}.json').read_text())
        landmark_ids.update(p['component_id'] for p in points['point_details'])
    if REMOVED & landmark_ids:
        raise ValueError('Removal would affect current landmark components')
    original = read_glb(args.source)
    kept, removed = [], []
    for path, parts in original:
        component_id, name = path[-1].split('_', 1)
        component_id = int(component_id)
        if component_id in REMOVED:
            removed.append({'component_id': component_id, 'name': name,
                            'triangles': sum(len(f) for _, f, _ in parts)})
        else:
            kept.append((component_id, name, parts))
    if {r['component_id'] for r in removed} != REMOVED:
        raise ValueError('Source does not contain all selected components')
    args.output.mkdir(parents=True)
    export_glb(args.output / 'radar-review.glb', kept)
    reopened = read_glb(args.output / 'radar-review.glb')
    if len(reopened) != len(kept):
        raise ValueError('Retained component count mismatch')
    for (component_id, name, parts), (path, loaded) in zip(kept, reopened):
        if path != [f'{component_id:02d}_{name}'] or len(parts) != len(loaded):
            raise ValueError('Retained assembly mismatch')
        for (xyz, faces, color), (new_xyz, new_faces, new_color) in zip(parts, loaded):
            if not (np.array_equal(xyz, new_xyz) and np.array_equal(faces, new_faces) and color == new_color):
                raise ValueError('Retained geometry changed')
    subprocess.run([sys.executable, '-m', 'tool.map_processing.mesh.export_2027_colored_ply',
                    '--source', str(args.output / 'radar-review.glb'),
                    '--output', str(args.output / 'radar-review-cad-mm-colored.ply')], check=True)
    if args.preview:
        render_comparison(args.source, args.output)
    report = {'schema': 'ysu.radar.user_component_filter.v1',
              'date': '2026-12-09', 'source_sha256': digest(args.source),
              'removed': removed, 'retained_components': len(kept),
              'retained_geometry_exact': True, 'landmark_components_retained': sorted(landmark_ids),
              'before_triangles': sum(len(f) for _, parts in original for _, f, _ in parts),
              'after_triangles': sum(len(f) for _, _, parts in kept for _, f, _ in parts),
              'coordinates': {'glb': 'metres glTF (X,Z,-Y) from CAD', 'ply': 'CAD XYZ millimetres'},
              'limitations': ['Removed assemblies are absent for ray intersection and occlusion',
                              'No field positioning acceptance or production configuration change'],
              'files': {p.name: {'bytes': p.stat().st_size, 'sha256': digest(p)}
                        for p in args.output.iterdir() if p.is_file()}}
    (args.output / 'manifest.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
