"""Optional Blender-rendered 3D title overlay for the opening of a documentary.

This is a restrained 3D typography layer, not a claim to reconstruct historical objects.
If Blender is unavailable or rendering fails, the master is left unchanged.
"""
import hashlib
import json
import shutil
import subprocess
from pathlib import Path


def _fingerprint(path, title):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        digest.update(stream.read(1 << 20))
    digest.update(str(Path(path).stat().st_size).encode())
    digest.update(str(title).encode("utf-8"))
    return digest.hexdigest()


def blender_script(title, output):
    safe_title = json.dumps(" ".join(str(title).split())[:90], ensure_ascii=False)
    safe_output = json.dumps(str(Path(output).resolve()))
    return f"""
import bpy, math
from mathutils import Vector
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
scene = bpy.context.scene
scene.render.engine = 'BLENDER_EEVEE_NEXT'
scene.render.resolution_x = 1920
scene.render.resolution_y = 1080
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = 'PNG'
scene.render.image_settings.color_mode = 'RGBA'
scene.render.film_transparent = True
scene.render.filepath = {safe_output}
scene.world.color = (0.0, 0.0, 0.0)
def material(name, color, metallic, emission):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1.0)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get('Principled BSDF')
    bsdf.inputs['Base Color'].default_value = (*color, 1.0)
    bsdf.inputs['Metallic'].default_value = metallic
    bsdf.inputs['Roughness'].default_value = 0.28
    bsdf.inputs['Emission Color'].default_value = (*color, 1.0)
    bsdf.inputs['Emission Strength'].default_value = emission
    return mat
gold = material('Documentary Gold', (0.95, 0.62, 0.16), 0.72, 0.22)
white = material('Soft White', (0.88, 0.92, 1.0), 0.25, 0.18)
def add_text(body, size, y, mat, extrude, bevel):
    data = bpy.data.curves.new('3D Typography', type='FONT')
    data.body = body
    data.align_x = 'CENTER'
    data.align_y = 'CENTER'
    data.size = size
    data.extrude = extrude
    data.bevel_depth = bevel
    data.bevel_resolution = 3
    obj = bpy.data.objects.new(body, data)
    scene.collection.objects.link(obj)
    obj.location = (0, y, 0)
    obj.data.materials.append(mat)
    return obj
title = {safe_title}
main = add_text(title, 0.82, 0.12, gold, 0.055, 0.012)
main.scale.x = min(1.0, 42.0 / max(1, len(title)))
add_text('EVIDENCE-LED DOCUMENTARY', 0.22, -0.82, white, 0.018, 0.004)
def line(name, y, width, mat):
    curve = bpy.data.curves.new(name, 'CURVE')
    curve.dimensions = '3D'
    curve.bevel_depth = 0.012
    curve.bevel_resolution = 3
    spline = curve.splines.new('POLY')
    spline.points.add(1)
    spline.points[0].co = (-width, y, 0, 1)
    spline.points[1].co = (width, y, 0, 1)
    obj = bpy.data.objects.new(name, curve)
    scene.collection.objects.link(obj)
    obj.data.materials.append(mat)
line('Top accent', 0.78, 2.5, gold)
line('Bottom accent', -1.12, 2.5, gold)
bpy.ops.object.camera_add(location=(0, 0, 14))
camera = bpy.context.object
camera.data.type = 'ORTHO'
camera.data.ortho_scale = 9.2
scene.camera = camera
for location, energy, size in [((-4, 4, 7), 1200, 5), ((4, -2, 6), 800, 4)]:
    bpy.ops.object.light_add(type='AREA', location=location)
    light = bpy.context.object
    light.data.energy = energy
    light.data.shape = 'DISK'
    light.data.size = size
    light.rotation_euler = (0, 0, 0)
scene.render.image_settings.color_depth = '8'
scene.view_settings.view_transform = 'Standard'
scene.camera.data.lens = 50
bpy.ops.render.render(write_still=True)
"""


def apply_intro(video_path, title, workdir, duration=4.0):
    """Render and composite one transparent 3D title; return a truthful status report."""
    video_path, workdir = Path(video_path), Path(workdir)
    blender = shutil.which("blender")
    report = {"status": "skipped", "reason": "Blender executable not installed",
              "title": " ".join(str(title).split())[:90]}
    if not blender or not video_path.is_file():
        return report
    marker = workdir / "three_d_intro.json"
    fingerprint = _fingerprint(video_path, title)
    try:
        if marker.is_file():
            saved = json.loads(marker.read_text(encoding="utf-8"))
            if saved.get("fingerprint") == fingerprint and saved.get("status") == "applied":
                return saved
    except (OSError, ValueError, TypeError):
        pass
    workdir.mkdir(parents=True, exist_ok=True)
    png, script = workdir / "three_d_title.png", workdir / "three_d_title.py"
    temporary = video_path.with_name(video_path.stem + ".3dtmp.mp4")
    script.write_text(blender_script(title, png), encoding="utf-8")
    try:
        render = subprocess.run([blender, "-b", "--python", str(script)],
                                capture_output=True, text=True, timeout=240)
        if render.returncode or not png.is_file() or png.stat().st_size < 1000:
            report["reason"] = "Blender render failed or produced no transparent title"
            report["detail"] = (render.stderr or render.stdout)[-700:]
            return report
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(video_path),
             "-loop", "1", "-framerate", "30", "-i", str(png),
             "-filter_complex",
             f"[1:v]scale=1500:-1,format=rgba,fade=t=in:st=0:d=0.45:alpha=1,"
             f"fade=t=out:st={max(0.5, duration - 0.7):.2f}:d=0.45:alpha=1[title];"
             f"[0:v][title]overlay=(W-w)/2:(H-h)/2:enable='between(t,0,{duration:.2f})'[v]",
             "-map", "[v]", "-map", "0:a", "-c:v", "libx264", "-preset", "veryfast",
             "-crf", "19", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart",
             "-t", str(duration + 0.01), str(temporary)],
            capture_output=True, text=True, timeout=600)
        if result.returncode or not temporary.is_file() or temporary.stat().st_size < 100000:
            report["reason"] = "FFmpeg 3D title composite failed"
            report["detail"] = result.stderr[-700:]
            return report
        # Overlay only the intro segment while retaining the full original duration.
        full = video_path.with_name(video_path.stem + ".3dfull.mp4")
        finish = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(video_path),
             "-i", str(temporary), "-filter_complex",
             "[0:v][1:v]overlay=0:0:enable='between(t,0,4)'[v]",
             "-map", "[v]", "-map", "0:a", "-c:v", "libx264", "-preset", "veryfast",
             "-crf", "19", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart",
             str(full)], capture_output=True, text=True, timeout=900)
        temporary.unlink(missing_ok=True)
        if finish.returncode or not full.is_file() or full.stat().st_size < 100000:
            full.unlink(missing_ok=True)
            report["reason"] = "full-length 3D composite failed"
            report["detail"] = finish.stderr[-700:]
            return report
        full.replace(video_path)
        report = {"status": "applied", "reason": "", "fingerprint": _fingerprint(video_path, title),
                  "title": " ".join(str(title).split())[:90], "renderer": "Blender + FFmpeg"}
        marker.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report
    except (OSError, subprocess.SubprocessError) as exc:
        report["reason"] = type(exc).__name__
        return report
    finally:
        temporary.unlink(missing_ok=True)
