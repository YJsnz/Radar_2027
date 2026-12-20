#!/usr/bin/env python3
"""Create a separate component-filtered radar mesh; never edit the source CAD."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import time

import numpy as np

from tool import ROOT
from tool.map_processing.assets.build_2027_terrain import node_transform

# One-based IDs in the version-bound 81-leaf assembly, not renderer actor order.
REMOVED_GROUPS = {
    'central_assembly_internal_mechanisms': [3, 4, 5, 6],
    'central_tall_detailed_assemblies': [14, 15, 16, 17],
    'dart_equipment_keep_wooden_enclosure': [29, 30, 31, 32, 33, 41, 42, 43, 44, 45],
    'small_auxiliary_mechanisms': [26, 27, 38, 39, 48, 49, 52, 53, 76, 77],
    'resource_internal_small_mechanisms': list(range(56, 62)) + list(range(64, 70)),
    'base_upper_equipment_keep_foundation': [78, 79, 80, 81],
}


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def read_glb(path):
    raw = Path(path).read_bytes()
    magic, version, length = struct.unpack_from('<III', raw)
    if magic != 0x46546C67 or version != 2 or length != len(raw):
        raise ValueError('Expected complete GLB 2.0')
    size, kind = struct.unpack_from('<II', raw, 12)
    if kind != 0x4E4F534A:
        raise ValueError('Missing GLB JSON')
    doc = json.loads(raw[20:20 + size])
    offset = 20 + size
    size, kind = struct.unpack_from('<II', raw, offset)
    if kind != 0x004E4942:
        raise ValueError('Missing embedded binary buffer')
    binary = raw[offset + 8:offset + 8 + size]

    def array(index):
        item = doc['accessors'][index]
        view = doc['bufferViews'][item['bufferView']]
        if 'sparse' in item or view.get('buffer', 0) != 0:
            raise ValueError('Unsupported accessor')
        dtype = np.dtype({5126: '<f4', 5125: '<u4', 5123: '<u2', 5121: 'u1'}[item['componentType']])
        width = {'SCALAR': 1, 'VEC3': 3}[item['type']]
        return np.ndarray((item['count'], width), dtype=dtype, buffer=binary,
                          offset=view.get('byteOffset', 0) + item.get('byteOffset', 0),
                          strides=(view.get('byteStride', width * dtype.itemsize), dtype.itemsize))

    leaves = []

    def visit(index, parent, path):
        node = doc['nodes'][index]
        matrix = parent @ node_transform(node)
        path = path + [node.get('name', '')]
        if 'mesh' in node:
            parts = []
            for primitive in doc['meshes'][node['mesh']]['primitives']:
                if primitive.get('mode', 4) != 4:
                    raise ValueError('Only triangle meshes supported')
                xyz = array(primitive['attributes']['POSITION']).astype(np.float64)
                xyz = xyz @ matrix[:3, :3].T + matrix[:3, 3]
                faces = array(primitive['indices']).reshape(-1, 3).astype(np.int64)
                if faces.min() < 0 or faces.max() >= len(xyz) or not np.isfinite(xyz).all():
                    raise ValueError('Invalid geometry')
                material = doc.get('materials', [])[primitive['material']] if 'material' in primitive else {}
                color = material.get('pbrMetallicRoughness', {}).get('baseColorFactor', [0.6, 0.6, 0.6, 1])
                parts.append((xyz, faces, color))
            leaves.append((path, parts))
        for child in node.get('children', []):
            visit(child, matrix, path)

    for node in doc['scenes'][doc.get('scene', 0)]['nodes']:
        visit(node, np.eye(4), [])
    return leaves


def export_glb(path, leaves):
    doc = {'asset': {'version': '2.0', 'generator': 'YSU radar component filter v1'},
           'scene': 0, 'scenes': [{'nodes': []}], 'nodes': [], 'meshes': [],
           'materials': [], 'accessors': [], 'bufferViews': [], 'buffers': []}
    binary = bytearray()

    def append(data, kind, component_type, target):
        data = np.ascontiguousarray(data)
        binary.extend(b'\x00' * (-len(binary) % 4))
        offset = len(binary)
        binary.extend(data.tobytes())
        view = len(doc['bufferViews'])
        doc['bufferViews'].append({'buffer': 0, 'byteOffset': offset, 'byteLength': data.nbytes, 'target': target})
        accessor = {'bufferView': view, 'componentType': component_type, 'count': len(data), 'type': kind}
        if kind == 'VEC3':
            accessor.update(min=data.min(axis=0).tolist(), max=data.max(axis=0).tolist())
        doc['accessors'].append(accessor)
        return len(doc['accessors']) - 1

    for component_id, name, parts in leaves:
        primitives = []
        for xyz, faces, color in parts:
            position = append(xyz.astype('<f4'), 'VEC3', 5126, 34962)
            indices = append(faces.astype('<u4').ravel(), 'SCALAR', 5125, 34963)
            material = len(doc['materials'])
            doc['materials'].append({'doubleSided': True, 'pbrMetallicRoughness': {
                'baseColorFactor': color, 'metallicFactor': 0, 'roughnessFactor': 1}})
            primitives.append({'attributes': {'POSITION': position}, 'indices': indices, 'material': material, 'mode': 4})
        index = len(doc['nodes'])
        doc['nodes'].append({'name': f'{component_id:02d}_{name}', 'mesh': index,
                             'extras': {'source_component_id': component_id}})
        doc['meshes'].append({'primitives': primitives})
        doc['scenes'][0]['nodes'].append(index)
    doc['buffers'] = [{'byteLength': len(binary)}]
    header = json.dumps(doc, ensure_ascii=False, separators=(',', ':')).encode()
    header += b' ' * (-len(header) % 4)
    binary.extend(b'\x00' * (-len(binary) % 4))
    total = 12 + 8 + len(header) + 8 + len(binary)
    path.write_bytes(struct.pack('<III', 0x46546C67, 2, total) + struct.pack('<II', len(header), 0x4E4F534A)
                     + header + struct.pack('<II', len(binary), 0x004E4942) + binary)


def render_comparison(source, output):
    import vtk
    from PIL import Image, ImageDraw
    timings = {}
    for name, path in [('full', source), ('lite', output / 'radar-review.glb')]:
        started = time.perf_counter()
        window = vtk.vtkRenderWindow()
        window.SetOffScreenRendering(1)
        window.SetSize(1200, 800)
        importer = vtk.vtkGLTFImporter()
        importer.SetFileName(str(path))
        importer.SetRenderWindow(window)
        importer.Update()
        renderer = window.GetRenderers().GetFirstRenderer()
        renderer.SetBackground(.94, .96, .98)
        actors = renderer.GetActors()
        actors.InitTraversal()
        for _ in range(actors.GetNumberOfItems()):
            actors.GetNextActor().GetProperty().LightingOff()
        camera = renderer.GetActiveCamera()
        camera.SetPosition(24, 23, 31)
        camera.SetFocalPoint(0, -1.5, -1.6)
        camera.SetViewUp(0, 1, 0)
        camera.SetParallelProjection(True)
        camera.SetParallelScale(16)
        renderer.ResetCameraClippingRange()
        window.Render()
        capture = vtk.vtkWindowToImageFilter()
        capture.SetInput(window)
        capture.Update()
        writer = vtk.vtkPNGWriter()
        writer.SetFileName(str(output / (name + '-oblique.png')))
        writer.SetInputConnection(capture.GetOutputPort())
        writer.Write()
        timings[name] = time.perf_counter() - started
        window.Finalize()
    combined = Image.new('RGB', (2400, 850), 'white')
    draw = ImageDraw.Draw(combined)
    for x, name, label in [(0, 'full', 'Full model'), (1200, 'lite', 'Radar lite')]:
        combined.paste(Image.open(output / (name + '-oblique.png')).convert('RGB'), (x, 50))
        draw.text((x + 25, 15), label, fill='black')
    combined.save(output / 'comparison.png')
    return timings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / 'tool/data/map2027/field.glb')
    parser.add_argument('--output', type=Path, default=ROOT / 'tool/data/map2027/radar-lite-v1')
    parser.add_argument('--preview', action='store_true', help='Render same-camera before/after images with VTK (requires display support)')
    args = parser.parse_args()
    started = time.perf_counter()
    cad = ROOT / 'vision/images-2027/cad-v1.0.0'
    manifest = json.loads((cad / 'manifest.json').read_text())
    geometry = json.loads((ROOT / 'tool/data/map2027/geometry.json').read_text())
    point_archive = json.loads((ROOT / 'docs/2027-adaptation/map2027-selected-points-v1/points_B.json').read_text())
    if (digest(args.source) != point_archive['cad_mesh_sha256']
            or geometry['source_sha256'] != manifest['source_sha256']
            or digest(cad / 'manifest.json') != point_archive['cad_manifest_sha256']
            or digest(cad / 'components.json') != manifest['files']['components.json']['sha256']):
        raise ValueError('Source model or CAD manifest differs from reviewed landmark archive')
    components = json.loads((cad / 'components.json').read_text())
    leaves = read_glb(args.source)
    if len(leaves) != 81 or [p for p, _ in leaves] != [c['path'] for c in components]:
        raise ValueError('Assembly differs from the reviewed 81-component model')
    if args.output.exists():
        raise ValueError('Output already exists; choose a new versioned directory')
    args.output.mkdir(parents=True)
    removed = {i: reason for reason, ids in REMOVED_GROUPS.items() for i in ids}
    rows, kept = [], []
    all_vertices, all_faces, offset = [], [], 0
    for index, ((path, parts), component) in enumerate(zip(leaves, components), 1):
        triangles = sum(len(f) for _, f, _ in parts)
        rows.append({'component_id': index, 'path': path, 'triangles': triangles,
                     'action': 'remove' if index in removed else 'keep',
                     'reason': removed.get(index, 'retain_structure_or_unreviewed_component')})
        if index in removed:
            continue
        kept.append((index, component['name'], parts))
        for xyz, faces, _ in parts:
            # Export PLY in CAD XYZ millimetres, with all assembly transforms baked.
            cad_xyz = np.column_stack((xyz[:, 0], -xyz[:, 2], xyz[:, 1])) * 1000
            all_vertices.append(cad_xyz)
            all_faces.append(faces + offset)
            offset += len(xyz)
    import open3d as o3d
    mesh = o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector(np.vstack(all_vertices)),
                                    o3d.utility.Vector3iVector(np.vstack(all_faces)))
    mesh.remove_duplicated_vertices()
    mesh.remove_duplicated_triangles()
    mesh.remove_unreferenced_vertices()
    ply = args.output / 'radar-terrain-cad-mm.ply'
    if not o3d.io.write_triangle_mesh(str(ply), mesh, write_ascii=False):
        raise RuntimeError('PLY export failed')
    export_glb(args.output / 'radar-review.glb', kept)
    # Reopen both deliverables; compare world-space geometry and landmark retention.
    restored = o3d.io.read_triangle_mesh(str(ply))
    if (not np.array_equal(restored.triangles, mesh.triangles)
            or not np.allclose(restored.vertices, mesh.vertices, rtol=0, atol=1e-8)):
        raise ValueError('PLY roundtrip mismatch')
    reopened = read_glb(args.output / 'radar-review.glb')
    if len(reopened) != len(kept):
        raise ValueError('GLB component count changed')
    if sum(len(f) for _, parts in reopened for _, f, _ in parts) != sum(r['triangles'] for r in rows if r['action'] == 'keep'):
        raise ValueError('GLB roundtrip mismatch')
    max_roundtrip_mm = 0.0
    for (_, _, original), (_, loaded) in zip(kept, reopened):
        if len(original) != len(loaded):
            raise ValueError('GLB primitive count changed')
        for (xyz, faces, _), (new_xyz, new_faces, _) in zip(original, loaded):
            if not np.array_equal(faces, new_faces):
                raise ValueError('GLB topology changed')
            max_roundtrip_mm = max(max_roundtrip_mm, float(np.abs(xyz - new_xyz).max() * 1000))
    if max_roundtrip_mm > 0.002:
        raise ValueError('GLB position serialization error exceeds 0.002 mm')
    preview_timings = render_comparison(args.source, args.output) if args.preview else None
    landmark_ids = set()
    for side in 'BR':
        points = json.loads((ROOT / f'docs/2027-adaptation/map2027-selected-points-v1/points_{side}.json').read_text())
        landmark_ids.update(p['component_id'] for p in points['point_details'])
    if landmark_ids & removed.keys():
        raise ValueError('Attempted to remove a current landmark component')
    report = {'schema': 'ysu.radar.filtered_mesh.v1', 'profile': 'rmuc2027-v1.0.0-radar-lite1',
              'source_step_sha256': geometry['source_sha256'], 'source_glb_sha256': digest(args.source),
              'cad_manifest_sha256': digest(cad / 'manifest.json'),
              'source_triangles': sum(r['triangles'] for r in rows),
              'retained_triangles_before_welding': sum(r['triangles'] for r in rows if r['action'] == 'keep'),
              'ply_triangles': len(mesh.triangles), 'ply_vertices': len(mesh.vertices),
              'source_bytes': args.source.stat().st_size,
              'glb_roundtrip_max_coordinate_error_mm': max_roundtrip_mm,
              'single_load_render_png_seconds': preview_timings,
              'retained_components': len(kept), 'removed_components': len(removed),
              'landmark_components_retained': sorted(landmark_ids),
              'coordinates': {'radar-review.glb': 'metres glTF (X,Z,-Y) from CAD',
                              'radar-terrain-cad-mm.ply': 'CAD XYZ millimetres, NOT old 2026 PLY axes/metres'},
              'cad_to_field_cm': manifest['cad_to_field_cm'],
              'limitations': ['component filtering only; no vertex decimation', 'not certified traversable terrain',
                              'removed parts no longer available for occlusion checking',
                              'ambiguous component names are not asserted to be energy mechanism'],
              'components': rows,
              'files': {p.name: {'bytes': p.stat().st_size, 'sha256': digest(p)} for p in args.output.iterdir() if p.is_file()},
              'elapsed_seconds': time.perf_counter() - started}
    (args.output / 'manifest.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({k: v for k, v in report.items() if k not in ['components', 'files', 'coordinates', 'limitations', 'cad_to_field_cm']}, indent=2))


if __name__ == '__main__':
    main()
