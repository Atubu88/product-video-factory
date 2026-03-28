import json
import shlex
import subprocess
from pathlib import Path
from .paths import job_dir


def _run(cmd: str):
    p = subprocess.run(cmd, shell=True, text=True, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(f'Command failed:\n{cmd}\n\n{p.stderr}')


def _escape_drawtext(text: str) -> str:
    # Minimal escaping for ffmpeg drawtext
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


def _scene_vf(target: dict, effect: str, duration: float | None = None) -> str:
    w, h = target['width'], target['height']
    effect = (effect or 'none').strip().lower()

    base = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"

    # build dynamic sizes relative to target frame so the same effect works
    # for fullscreen (1080x1920) and square inserts (1080x1080)
    sw_soft, sh_soft = int(w * 1.13), int(h * 1.13)
    sw_norm, sh_norm = int(w * 1.18), int(h * 1.18)
    sw_aggr, sh_aggr = int(w * 1.26), int(h * 1.26)

    if effect == 'dynamic_photo':
        return (
            f"scale={sw_norm}:{sh_norm}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}:"
            "x='(in_w-out_w)/2 + sin(t*1.8)*16':"
            "y='(in_h-out_h)/2 + cos(t*1.4)*12',"
            "rotate='0.010*sin(2*PI*t/3.0)':c=black@0"
        )
    if effect == 'dynamic_photo_soft':
        return (
            f"scale={sw_soft}:{sh_soft}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}:"
            "x='(in_w-out_w)/2 + sin(t*1.2)*8':"
            "y='(in_h-out_h)/2 + cos(t*1.0)*6',"
            "rotate='0.004*sin(2*PI*t/3.5)':c=black@0"
        )
    if effect == 'dynamic_photo_aggressive':
        return (
            f"scale={sw_aggr}:{sh_aggr}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}:"
            "x='(in_w-out_w)/2 + sin(t*2.3)*24':"
            "y='(in_h-out_h)/2 + cos(t*1.8)*18',"
            "rotate='0.016*sin(2*PI*t/2.4)':c=black@0"
        )
    if effect == 'zoom_in':
        # Clearly visible push-in
        return (
            f"scale={int(w*1.6)}:{int(h*1.6)}:force_original_aspect_ratio=increase,"
            f"zoompan=z='min(1.45,1+0.004*on)':d=1:s={w}x{h}:fps=30"
        )
    if effect == 'zoom_in_once':
        # One-way zoom in for the whole scene.
        fps = 30
        d = max(1.0, float(duration or 4.0))
        n_total = max(2, int(round(d * fps)))
        return (
            f"scale={int(w*1.8)}:{int(h*1.8)}:force_original_aspect_ratio=increase,"
            f"zoompan=z='1.00+0.45*on/{n_total}':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps={fps}"
        )
    if effect == 'zoom_out_once':
        # One-way zoom out for the whole scene.
        fps = 30
        d = max(1.0, float(duration or 4.0))
        n_total = max(2, int(round(d * fps)))
        return (
            f"scale={int(w*1.8)}:{int(h*1.8)}:force_original_aspect_ratio=increase,"
            f"zoompan=z='1.45-0.45*on/{n_total}':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps={fps}"
        )
    if effect == 'zoom_in_out':
        # Strong in/out pulse so movement is obvious even on static product photos.
        return (
            f"scale={int(w*1.8)}:{int(h*1.8)}:force_original_aspect_ratio=increase,"
            f"zoompan=z='1.18+0.22*sin(2*PI*on/75)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps=30"
        )
    if effect == 'zoom_premium':
        # Clearly visible smooth in/out zoom based on frame-time (works reliably on still images).
        return (
            f"scale={int(w*1.6)}:{int(h*1.6)}:force_original_aspect_ratio=increase,"
            "scale='iw*(1.00+0.20*sin(2*PI*t/2.8))':'ih*(1.00+0.20*sin(2*PI*t/2.8))':eval=frame,"
            f"crop={w}:{h}:x='(in_w-out_w)/2':y='(in_h-out_h)/2'"
        )
    if effect == 'zoom_out_in_once':
        # One clear cycle per scene via zoompan (reliable on still images):
        # first half zoom out (1.45 -> 1.00), second half zoom in (1.00 -> 1.45).
        fps = 30
        d = max(1.0, float(duration or 4.0))
        n_total = max(2, int(round(d * fps)))
        n_half = max(1, n_total // 2)
        return (
            f"scale={int(w*1.8)}:{int(h*1.8)}:force_original_aspect_ratio=increase,"
            f"zoompan=z='if(lte(on,{n_half}),1.45-0.45*on/{n_half},1.0+0.45*(on-{n_half})/{n_half})':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps={fps}"
        )
    if effect == 'pan_left':
        return (
            "scale=1360:2410:force_original_aspect_ratio=increase,"
            "crop=1080:1920:x='(in_w-out_w) - t*30':y='(in_h-out_h)/2'"
        )
    if effect == 'parallax_soft':
        # Premium subtle parallax: slow zoom + gentle x/y drift.
        sw, sh = int(w * 1.22), int(h * 1.22)
        return (
            f"scale={sw}:{sh}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}:"
            "x='(in_w-out_w)/2 + sin(2*PI*t/5.2)*18':"
            "y='(in_h-out_h)/2 + cos(2*PI*t/6.4)*10'"
        )

    return base


def _duration_sec(path: Path) -> float:
    out = subprocess.check_output(
        [
            'ffprobe', '-v', 'error', '-show_entries', 'format=duration',
            '-of', 'default=noprint_wrappers=1:nokey=1', str(path)
        ],
        text=True,
    ).strip()
    return float(out)


def render(job_id: str) -> Path:
    jd = job_dir(job_id)
    tl = json.loads((jd / 'timeline.json').read_text(encoding='utf-8'))
    target = tl['target']
    scenes = tl['scenes']
    script_path = jd / 'script.json'
    script = json.loads(script_path.read_text(encoding='utf-8')) if script_path.exists() else {}

    out_dir = jd / 'output'
    tmp = out_dir / 'tmp'
    tmp.mkdir(parents=True, exist_ok=True)

    layout = (tl.get('layout') or 'fullscreen').strip().lower()
    top_text_raw = (script.get('top_text') or script.get('title') or '')
    bottom_text_raw = (script.get('bottom_text') or script.get('price_text') or '')
    top_text = _escape_drawtext(top_text_raw)
    bottom_text = _escape_drawtext(bottom_text_raw)

    # Drawtext newline handling is most reliable via textfile.
    top_text_file = tmp / 'top_text.txt'
    bottom_text_file = tmp / 'bottom_text.txt'
    top_text_file.write_text(top_text_raw, encoding='utf-8')
    bottom_text_file.write_text(bottom_text_raw, encoding='utf-8')

    clip_paths = []
    for s in scenes:
        src = Path(s['media_path'])
        dur = float(s['duration'])
        clip = tmp / f"scene_{s['idx']:03d}.mp4"
        clip_paths.append(clip)

        text = _escape_drawtext(s.get('text', ''))
        text_vf = (
            f"drawtext=text='{text}':fontcolor=white:fontsize=52:line_spacing=12:"
            "x=70:y=1600:borderw=2:bordercolor=black@0.45:shadowx=2:shadowy=2:shadowcolor=black@0.35"
            if text else ""
        )

        if src.suffix.lower() in {'.jpg', '.jpeg', '.png', '.webp'}:
            if layout == 'white_center_square':
                # White 1080x1920 canvas + animated square media (1080x1080) centered.
                sq = _scene_vf({'width': 1080, 'height': 1080}, s.get('effect', 'none'), dur)
                overlay = "overlay=x=0:y=420"
                top = (
                    f"drawtext=textfile='{top_text_file}':fontcolor=black:fontsize=68:line_spacing=10:borderw=3:bordercolor=black:x=(w-text_w)/2:y=120"
                    if top_text_raw else ""
                )
                bottom = (
                    f"drawtext=textfile='{bottom_text_file}':fontcolor=#d32f2f:fontsize=66:borderw=2:bordercolor=#d32f2f:x=(w-text_w)/2:y=1760"
                    if bottom_text_raw else ""
                )
                chain = [
                    f"[1:v]{sq}[sq]",
                    "[0:v][sq]overlay=x=0:y=420[base]"
                ]
                last='[base]'
                if top:
                    chain.append(f"{last}{top}[t1]")
                    last='[t1]'
                if bottom:
                    chain.append(f"{last}{bottom}[t2]")
                    last='[t2]'
                vf_complex=';'.join(chain)
                cmd = (
                    f"ffmpeg -y -f lavfi -i color=c=white:s=1080x1920:r={target['fps']}:d={dur} -loop 1 -t {dur} -i {shlex.quote(str(src))} "
                    f"-filter_complex \"{vf_complex}\" -map {last} "
                    f"-r {target['fps']} -c:v {target['video_codec']} -g {target['fps']} -keyint_min {target['fps']} -sc_threshold 0 -pix_fmt {target['pix_fmt']} -an {shlex.quote(str(clip))}"
                )
            else:
                vf_core = _scene_vf(target, s.get('effect', 'none'), dur)
                vf = f"{vf_core},{text_vf}" if text_vf else vf_core
                cmd = (
                    f"ffmpeg -y -loop 1 -t {dur} -i {shlex.quote(str(src))} "
                    f"-vf \"{vf}\" "
                    f"-r {target['fps']} -c:v {target['video_codec']} -g {target['fps']} -keyint_min {target['fps']} -sc_threshold 0 -pix_fmt {target['pix_fmt']} -an {shlex.quote(str(clip))}"
                )
        else:
            if layout == 'white_center_square':
                sq = "scale=1080:1080:force_original_aspect_ratio=increase,crop=1080:1080"
                top = (
                    f"drawtext=textfile='{top_text_file}':fontcolor=black:fontsize=68:line_spacing=10:borderw=3:bordercolor=black:x=(w-text_w)/2:y=120"
                    if top_text_raw else ""
                )
                bottom = (
                    f"drawtext=textfile='{bottom_text_file}':fontcolor=#d32f2f:fontsize=66:borderw=2:bordercolor=#d32f2f:x=(w-text_w)/2:y=1760"
                    if bottom_text_raw else ""
                )
                chain = [
                    f"[1:v]{sq}[sq]",
                    "[0:v][sq]overlay=x=0:y=420[base]"
                ]
                last='[base]'
                if top:
                    chain.append(f"{last}{top}[t1]")
                    last='[t1]'
                if bottom:
                    chain.append(f"{last}{bottom}[t2]")
                    last='[t2]'
                vf_complex=';'.join(chain)
                cmd = (
                    f"ffmpeg -y -f lavfi -i color=c=white:s=1080x1920:r={target['fps']}:d={dur} -stream_loop -1 -i {shlex.quote(str(src))} -t {dur} "
                    f"-filter_complex \"{vf_complex}\" -map {last} "
                    f"-r {target['fps']} -c:v {target['video_codec']} -g {target['fps']} -keyint_min {target['fps']} -sc_threshold 0 -pix_fmt {target['pix_fmt']} -an {shlex.quote(str(clip))}"
                )
            else:
                vf_core = f"scale={target['width']}:{target['height']}:force_original_aspect_ratio=increase,crop={target['width']}:{target['height']}"
                vf = f"{vf_core},{text_vf}" if text_vf else vf_core
                cmd = (
                    f"ffmpeg -y -stream_loop -1 -i {shlex.quote(str(src))} -t {dur} "
                    f"-vf \"{vf}\" "
                    f"-r {target['fps']} -c:v {target['video_codec']} -g {target['fps']} -keyint_min {target['fps']} -sc_threshold 0 -pix_fmt {target['pix_fmt']} -an {shlex.quote(str(clip))}"
                )
        _run(cmd)

    base_video = out_dir / 'base_video.mp4'

    # Transitions: if all cuts -> fast concat; otherwise xfade chain.
    transitions = [(s.get('transition_out') or 'cut').strip().lower() for s in scenes]
    has_non_cut = any(t not in {'cut', 'none'} for t in transitions[:-1])

    if not has_non_cut:
        concat_list = tmp / 'concat.txt'
        concat_list.write_text('\n'.join([f"file '{p}'" for p in clip_paths]), encoding='utf-8')
        _run(f"ffmpeg -y -f concat -safe 0 -i {shlex.quote(str(concat_list))} -c copy {shlex.quote(str(base_video))}")
    else:
        # Build xfade chain across scene clips.
        transition_map = {
            'fade': 'fade',
            'crossfade': 'fade',
            'dissolve': 'fade',
            'slide_left': 'slideleft',
            'slide_right': 'slideright',
            'slide_up': 'slideup',
            'slide_down': 'slidedown',
            'push_left': 'slideleft',
            'push_right': 'slideright',
            'push_up': 'slideup',
            'push_down': 'slidedown',
            'zoom': 'zoomin',
            'zoom_in': 'zoomin',
            'flash_white': 'fadewhite',
            'flash_white_hard': 'fadewhite',
            'flash_zoom': 'distance'
        }
        # per-scene transition duration (fallback 0.25)
        default_d = float((scenes[0].get('transition_duration') if scenes else 0.25) or 0.25)

        inputs = ' '.join([f"-i {shlex.quote(str(p))}" for p in clip_paths])

        filter_parts = []
        # first stream label
        last = '[0:v]'
        offset = float(scenes[0]['duration'])

        for i in range(1, len(clip_paths)):
            tname = transitions[i - 1]
            trans = transition_map.get(tname, 'fade')
            out_label = f"[v{i}]"
            d = float((scenes[i - 1].get('transition_duration') or default_d))
            if scenes[i - 1].get('transition_duration') is None:
                if tname == 'flash_white':
                    d = 0.16
                elif tname == 'flash_white_hard':
                    d = 0.24
                elif tname == 'flash_zoom':
                    d = 0.22
            d = max(0.05, min(1.0, d))
            # xfade starts before previous segment end by duration d
            xfade_offset = max(0.0, offset - d)
            filter_parts.append(
                f"{last}[{i}:v]xfade=transition={trans}:duration={d}:offset={xfade_offset}{out_label}"
            )
            last = out_label
            offset += float(scenes[i]['duration']) - d

        filter_complex = ';'.join(filter_parts)
        _run(
            f"ffmpeg -y {inputs} -filter_complex \"{filter_complex}\" -map {last} "
            f"-r {target['fps']} -c:v {target['video_codec']} -pix_fmt {target['pix_fmt']} "
            f"{shlex.quote(str(base_video))}"
        )

    # Guardrail: normalize base video duration to timeline total_duration.
    # Needed because xfade overlaps can reduce visual duration.
    desired_total = float(tl.get('total_duration', 0.0) or 0.0)
    if desired_total > 0:
        actual_total = _duration_sec(base_video)
        if actual_total + 0.03 < desired_total:
            diff = desired_total - actual_total
            padded = out_dir / 'base_video_padded.mp4'
            _run(
                f"ffmpeg -y -i {shlex.quote(str(base_video))} "
                f"-vf tpad=stop_mode=clone:stop_duration={diff:.3f} "
                f"-r {target['fps']} -c:v {target['video_codec']} -pix_fmt {target['pix_fmt']} "
                f"{shlex.quote(str(padded))}"
            )
            base_video = padded

    voiceover = jd / 'input' / 'audio' / 'voiceover.mp3'
    final = out_dir / f"{job_id}_final.mp4"

    out_t = desired_total if desired_total > 0 else _duration_sec(base_video)

    if voiceover.exists():
        _run(
            f"ffmpeg -y -i {shlex.quote(str(base_video))} -i {shlex.quote(str(voiceover))} "
            f"-filter_complex \"[1:a]apad[a]\" -map 0:v -map [a] "
            f"-c:v copy -c:a {target['audio_codec']} -b:a {target['audio_bitrate']} "
            f"-t {out_t:.3f} -movflags +faststart {shlex.quote(str(final))}"
        )
    else:
        _run(
            f"ffmpeg -y -i {shlex.quote(str(base_video))} -f lavfi -i anullsrc=channel_layout=stereo:sample_rate=44100 "
            f"-map 0:v -map 1:a -c:v copy -c:a {target['audio_codec']} -b:a {target['audio_bitrate']} "
            f"-t {out_t:.3f} -movflags +faststart {shlex.quote(str(final))}"
        )

    return final
