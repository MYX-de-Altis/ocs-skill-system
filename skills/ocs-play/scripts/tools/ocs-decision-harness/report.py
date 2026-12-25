"""Single-file offline report. No external JS, fonts, remote assets or external service."""
from pathlib import Path
import json

def report(result):
    payload=json.dumps(result,ensure_ascii=False,allow_nan=False,separators=(',',':')).replace('<',r'\u003c')
    return Path(__file__).with_name('dashboard.html').read_text('utf8').replace('__DATA__',payload)

