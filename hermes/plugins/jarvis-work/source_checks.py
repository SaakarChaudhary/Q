"""Bounded, read-only checks against the relevant section of each primary source."""
from concurrent.futures import ThreadPoolExecutor
import re
from urllib.request import urlopen

TELEGRAM = 'https://core.telegram.org/bots/api'
REPO = 'https://github.com/dkaraush/tinyasr'
CARD = 'https://huggingface.co/TelegramMessenger/TinyASR'
README = 'https://raw.githubusercontent.com/dkaraush/tinyasr/main/README.md'


def match(text):
    if len(text)>240 or not text.isprintable() or re.search(
            r'(?i)https?://|\b(?:and then|also|send (?:it|this|a|my|him|her)|post|upload|install|download|run|schedule|remind|write|create|build|compare|deploy|forward|email|monitor|save|translate)\b',text):
        return
    if re.search(r'(?i)\bsendvoice\b|telegram bot api.*voice',text) and re.search(
            r'(?i)\b(?:size|limit|cap|formats?|mb|large|big|maximum|max)\b',text):
        return 'voice'
    if re.search(r'(?i)\btinyasr\b',text) and re.search(
            r'(?i)\b(?:ram|memory|size|footprint|x86|big|large|heavy|mb|mib)\b',text):
        return 'asr'


def fetch(url):
    with urlopen(url,timeout=5) as response:
        content=response.read(2000001)
        if len(content)>2000000 or response.geturl()!=url:
            raise ValueError('Unexpected source')
        return content.decode('utf-8')


def voice(doc):
    section=doc.split('name="sendvoice"',1)[1].split('<h4',1)[0]
    body=re.sub(r'<[^>]+>','',section)
    size=re.search(r'voice messages of up to (\d+ MB) in size',body)[1]
    if not all(token in body for token in ('.OGG','OPUS','.MP3','.M4A')):
        raise ValueError('Formats changed')
    return (f'The [sendVoice section]({TELEGRAM}#sendvoice) explicitly limits voice messages to '
            f'{size}. It accepts OGG with Opus, MP3 and M4A.')


def asr(repo,card):
    def memory(doc):
        return re.search(r'(\d+) MiB in RAM',doc)[1]
    size=re.search(r'(\d+[–-]\d+) MiB gzipped',repo)[1]
    if not ('x86_64' in repo and 'AVX' in repo):
        raise ValueError('Architecture changed')
    return (f'The [TinyASR README]({REPO}) lists {size} MiB compressed per model and about '
            f'{memory(repo)} MiB of RAM. The [model card]({CARD}) estimates {memory(card)} MiB '
            'of RAM. These are published estimates. The repository lists x86-64 support with AVX.')


def read(source):
    if source=='voice':
        return voice(fetch(TELEGRAM))
    with ThreadPoolExecutor(max_workers=2) as pool:
        return asr(*pool.map(fetch,(README,CARD+'/raw/main/README.md')))
