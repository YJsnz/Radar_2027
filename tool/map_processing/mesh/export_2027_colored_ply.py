#!/usr/bin/env python3
"""Export the radar review GLB as colored CAD-millimetre PLY for ccViewer."""
import argparse
from pathlib import Path

import numpy as np
import open3d as o3d

from .simplify_2027_radar_mesh import read_glb
from tool import ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    directory = ROOT / 'tool/data/map2027/radar-lite-v1-verified'
    parser.add_argument('--source', type=Path, default=directory / 'radar-review.glb')
    parser.add_argument('--output', type=Path, default=directory / 'radar-review-cad-mm-colored.ply')
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError('Output already exists; choose a new filename')
    vertices, triangles, colors = [], [], []
    offset = 0
    for _, parts in read_glb(args.source):
        for xyz, faces, color in parts:
            vertices.append(np.column_stack((xyz[:, 0], -xyz[:, 2], xyz[:, 1])) * 1000)
            triangles.append(faces + offset)
            # glTF baseColorFactor is linear RGB; PLY viewer RGB is display sRGB.
            rgb = np.clip(np.asarray(color[:3]), 0, 1)
            srgb = np.where(rgb <= 0.0031308, 12.92 * rgb,
                            1.055 * rgb ** (1 / 2.4) - 0.055)
            colors.append(np.tile(srgb, (len(xyz), 1)))
            offset += len(xyz)
    mesh = o3d.geometry.TriangleMesh(
        o3d.utility.Vector3dVector(np.vstack(vertices)),
        o3d.utility.Vector3iVector(np.vstack(triangles)))
    # Keep primitive vertices separate so material boundaries retain their colors.
    mesh.vertex_colors = o3d.utility.Vector3dVector(np.vstack(colors))
    mesh.compute_vertex_normals()
    if not o3d.io.write_triangle_mesh(str(args.output), mesh, write_ascii=False):
        raise RuntimeError('Colored PLY export failed')
    print(f'{args.output}: {len(mesh.vertices)} vertices, {len(mesh.triangles)} triangles, '
          f'{args.output.stat().st_size} bytes')


if __name__ == '__main__':
    main()
