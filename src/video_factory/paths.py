from pathlib import Path

ROOT = Path('/home/fanfan/projects/product-video-factory')
JOBS = ROOT / 'jobs'
TEMPLATES = ROOT / 'templates'


def job_dir(job_id: str) -> Path:
    return JOBS / job_id
