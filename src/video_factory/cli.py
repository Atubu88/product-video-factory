import argparse
from pathlib import Path
from dotenv import load_dotenv
from .jobs import init_job
from .timeline import build_timeline
from .qc import run_qc
from .render import render
from .feed import ingest_feed
from .pipeline import run_feed_pipeline
from .tts_service import synthesize_job_voiceover


def main():
    load_dotenv()  # reads .env from current working dir when available
    # Always try project-root .env too (works even when started outside repo root).
    project_env = Path(__file__).resolve().parents[2] / '.env'
    load_dotenv(project_env, override=True)

    ap = argparse.ArgumentParser(prog='video-factory')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('init-job')
    p.add_argument('--job', required=True)

    p = sub.add_parser('build-timeline')
    p.add_argument('--job', required=True)
    p.add_argument('--template', required=True)

    p = sub.add_parser('ingest-feed')
    p.add_argument('--job', required=True)
    p.add_argument('--url', required=True)
    p.add_argument('--limit', type=int, default=0)

    p = sub.add_parser('run-feed')
    p.add_argument('--job', required=True)
    p.add_argument('--feed-url', required=True)
    p.add_argument('--template', required=True)
    p.add_argument('--product-index', type=int, default=0)
    p.add_argument('--product-id', default='')
    p.add_argument('--limit', type=int, default=0)
    p.add_argument('--strict-media', type=int, default=0)
    p.add_argument('--preserve-timeline', action='store_true')
    p.add_argument('--with-tts', action='store_true')
    p.add_argument('--tts-style', default='natural spoken Russian')
    p.add_argument('--tts-voice', default='')

    p = sub.add_parser('synth-voiceover')
    p.add_argument('--job', required=True)
    p.add_argument('--style', default='natural spoken Russian')
    p.add_argument('--voice', default='')

    p = sub.add_parser('qc')
    p.add_argument('--job', required=True)

    p = sub.add_parser('render')
    p.add_argument('--job', required=True)

    args = ap.parse_args()

    if args.cmd == 'init-job':
        path = init_job(args.job)
        print(path)
    elif args.cmd == 'build-timeline':
        path = build_timeline(args.job, args.template)
        print(path)
    elif args.cmd == 'ingest-feed':
        path = ingest_feed(args.job, args.url, args.limit)
        print(path)
    elif args.cmd == 'run-feed':
        out = run_feed_pipeline(
            args.job,
            args.feed_url,
            args.template,
            args.product_index,
            args.limit,
            args.product_id,
            args.strict_media,
            args.preserve_timeline,
            args.with_tts,
            args.tts_style,
            args.tts_voice,
        )
        print(out)
    elif args.cmd == 'synth-voiceover':
        out = synthesize_job_voiceover(args.job, style=args.style, voice=(args.voice or None))
        print(out)
    elif args.cmd == 'qc':
        report = run_qc(args.job)
        print(report)
    elif args.cmd == 'render':
        out = render(args.job)
        print(out)


if __name__ == '__main__':
    main()
