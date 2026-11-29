"""Rebuilds the MolderMedia decks as self-contained reveal.js sites.

Fetches each deck page and its media once, rewrites every reference to a
local file and writes one folder per deck into work/out/. The build stops
with an error when anything is missing, so a failed run never overwrites a
published site.
"""
import html as HT
import io
import json
import os
import re
import shutil
import sys
import tarfile
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urljoin, urlparse

import requests

CODE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.environ.get('BUILD_ROOT', os.path.join(CODE, 'work')))
BASE_URL = os.environ.get('BASE_URL', '').rstrip('/')
UA = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36'}
DECKS = {
    'video-portfolio': 'video-portfolio',
    'photography-portfolio': 'photography-portfolio',
    'sunshine-royale-motel': 'michel-molder-sunshine-royale-motel',
    'raamzicht': 'deck-e9aaf7',
}
SLUG2DIR = {v: k for k, v in DECKS.items()}
MEDIA_RE = re.compile(r'(?:https?:)?//(?:media\.slid\.es|s3\.amazonaws\.com/media-p\.slid\.es)/[^"\'\s)<>]+')
PAGE = open(os.path.join(CODE, 'template.html'), encoding='utf-8').read()
FLIX = ('<!DOCTYPE html><html><head><meta charset="utf-8"><title>Cinemagraph</title>'
        '<style>*{box-sizing:border-box;margin:0;padding:0;border:0}html,body{height:100%;width:100%;overflow:hidden;'
        'text-align:center;background:transparent}video{width:100%;height:100%}</style></head>'
        '<body><video autoplay loop muted playsinline src="@@V@@"></video></body></html>')
ROOT_INDEX = ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>MolderMedia</title>'
              '<meta http-equiv="refresh" content="0; url=video-portfolio/"></head>'
              '<body><a href="video-portfolio/">MolderMedia video portfolio</a></body></html>')


def get(url, timeout=90):
    r = requests.get(url, headers=UA, timeout=timeout)
    r.raise_for_status()
    return r


def prep():
    for d in ('src', 'lib/fonts', 'lib/css', 'out', 'reports'):
        os.makedirs(os.path.join(ROOT, d), exist_ok=True)
    for name, slug in DECKS.items():
        f = ROOT + '/src/' + name + '.html'
        if not os.path.exists(f):
            open(f, 'w', encoding='utf-8').write(get('https://slides.com/michelmolder/' + slug + '/fullscreen').text)
    if not os.path.exists(ROOT + '/lib/reveal/package/dist/reveal.js'):
        meta = get('https://registry.npmjs.org/reveal.js/6.0.2').json()
        tarfile.open(fileobj=io.BytesIO(get(meta['dist']['tarball']).content)).extractall(ROOT + '/lib/reveal', filter='data')
    t = open(ROOT + '/src/video-portfolio.html', encoding='utf-8').read()
    for key in ('deck-consumption', 'deck-v2'):
        if os.path.exists(ROOT + '/lib/css/' + key + '.css'):
            continue
        u = re.search(r'href="(//assets-v2\.slid\.es/assets/' + key + r'-[0-9a-f]+\.css)"', t).group(1)
        open(ROOT + '/lib/css/' + key + '.css', 'w', encoding='utf-8').write(get('https:' + u).text)
    for fam in ('montserrat', 'quicksand', 'opensans'):
        if os.path.exists(ROOT + '/lib/fonts/' + fam + '.css'):
            continue
        base = 'https://static.slid.es/fonts/v3/' + fam + '/'
        css = get(base + fam + '.css').text
        for fu in set(re.findall(r'url\(["\']?([^"\')]+)', css)):
            fn = fam + '-' + fu.split('/')[-1].split('?')[0]
            open(ROOT + '/lib/fonts/' + fn, 'wb').write(get(urljoin(base, fu)).content)
            css = css.replace(fu, fn)
        open(ROOT + '/lib/fonts/' + fam + '.css', 'w').write(css)


def local_name(u):
    p = urlparse(u if u.startswith('http') else 'https:' + u)
    parts = [x for x in p.path.split('/') if x]
    fn = re.sub(r'[^A-Za-z0-9._-]+', '_', unquote(parts[-1]))
    key = re.sub(r'[^A-Za-z0-9_-]+', '_', parts[-2]) if len(parts) > 1 else 'x'
    return key + '-' + fn


def fetch(job):
    url, dest = job
    full = HT.unescape(url)
    full = full if full.startswith('http') else 'https:' + full
    err = '?'
    for _ in range(3):
        try:
            with requests.get(full, headers=UA, timeout=120, stream=True) as r:
                if r.status_code != 200:
                    err = 'HTTP %s' % r.status_code
                    continue
                n = 0
                with open(dest + '.part', 'wb') as f:
                    for ch in r.iter_content(1 << 20):
                        f.write(ch)
                        n += len(ch)
                exp = int(r.headers.get('content-length') or n)
                if n != exp:
                    err = 'short %s/%s' % (n, exp)
                    continue
                os.replace(dest + '.part', dest)
                return {'url': full, 'file': os.path.basename(dest), 'bytes': n, 'ok': True}
        except Exception as e:  # network errors are retried, then reported
            err = str(e)[:80]
    return {'url': full, 'file': os.path.basename(dest), 'ok': False, 'err': err}


def build(name):
    slug = DECKS[name]
    out = ROOT + '/out/' + name
    os.makedirs(out + '/assets', exist_ok=True)
    os.makedirs(out + '/lib/fonts', exist_ok=True)
    t = open(ROOT + '/src/' + name + '.html', encoding='utf-8').read()
    cfg = json.loads(re.search(r'var SLConfig\s*=\s*(\{.*?\});\s*</script>', t, re.S).group(1))['deck']
    a = t.find('<div class="slides">') + len('<div class="slides">')
    b = t.rfind('</section>', 0, t.find('var SLConfig')) + len('</section>')
    slides = t[a:b]
    body_class = re.search(r'<body class="([^"]*)"', t).group(1)

    # Media hosted by slides.com: download once, point the markup at the local copy.
    raw = sorted(set(MEDIA_RE.findall(slides)), key=len, reverse=True)
    mapping, used = {}, {}
    for u in raw:
        ln = local_name(HT.unescape(u))
        key = HT.unescape(u).split('//', 1)[1].split('/', 1)[1]
        if ln in used and used[ln] != key:
            ln = str(len(used)) + '-' + ln
        used[ln] = key
        mapping[u] = ln
    jobs = {}
    for u, ln in mapping.items():
        jobs.setdefault(ln, u)
    todo = [(u, out + '/assets/' + ln) for ln, u in jobs.items() if not os.path.exists(out + '/assets/' + ln)]
    with ThreadPoolExecutor(6) as ex:
        res = list(ex.map(fetch, todo))
    for u, ln in mapping.items():
        slides = slides.replace(u, 'assets/' + ln)

    # Flixel cinemagraph embeds: keep the iframe, serve the video from a local page.
    extra = []

    def flix(m):
        fid = m.group(1)
        vf = 'flixel-' + fid + '.hd.mp4'
        if not os.path.exists(out + '/assets/' + vf):
            res.append(fetch(('https://cdn.flixel.com/flixel/' + fid + '.hd.mp4?v=1', out + '/assets/' + vf)))
        open(out + '/assets/flixel-' + fid + '.html', 'w').write(FLIX.replace('@@V@@', vf))
        extra.extend([vf, 'flixel-' + fid + '.html'])
        return 'data-src="assets/flixel-' + fid + '.html"'

    slides = re.sub(r'data-src="https://media\.flixel\.com/cinemagraph/([A-Za-z0-9]+)[^"]*"', flix, slides)

    # Link preview image for chat apps and social media.
    og = ''
    if BASE_URL:
        og = ('<meta property="og:title" content="%s">\n<meta property="og:type" content="website">\n'
              '<meta property="og:url" content="%s/%s/">\n') % (HT.escape(cfg['title']), BASE_URL, name)
        if cfg.get('thumbnail_url'):
            r = fetch((cfg['thumbnail_url'], out + '/assets/og-thumb.jpg'))
            if r['ok']:
                extra.append('og-thumb.jpg')
                og += ('<meta property="og:image" content="%s/%s/assets/og-thumb.jpg">\n'
                       '<meta name="twitter:card" content="summary_large_image">\n') % (BASE_URL, name)

    for f in os.listdir(out + '/assets'):
        if f not in jobs and f not in extra:
            os.remove(out + '/assets/' + f)

    # Links between decks become relative, so they keep working wherever the site lives.
    unresolved = []

    def relink(m):
        s, frag = m.group(1), m.group(2) or ''
        if s == slug:
            return 'href="%s"' % (frag or '#/')
        if s in SLUG2DIR:
            return 'href="../%s/index.html%s"' % (SLUG2DIR[s], frag)
        unresolved.append(m.group(0))
        return m.group(0)

    slides = re.sub(r'href="https?://slides\.com/michelmolder/([^/"#?]+)(?:/fullscreen|/embed)?/?(#[^"]*)?"', relink, slides)
    slides = re.sub(r'\sdata-(?:lazy-loaded|paused-by-reveal)=""', '', slides)
    slides = slides.replace('<video ', '<video controlslist="nodownload" ')
    left = sorted(set(re.findall(r'(?:https?:)?//[^"\'\s)<>]*(?:slid\.es|slides\.com)[^"\'\s)<>]*', slides)))

    fonts = [cfg['theme_font'], 'opensans'] if cfg['theme_font'] != 'opensans' else ['opensans']
    for fam in fonts:
        for fn in os.listdir(ROOT + '/lib/fonts'):
            if fn.startswith(fam):
                shutil.copy(ROOT + '/lib/fonts/' + fn, out + '/lib/fonts/' + fn)
    css = (open(ROOT + '/lib/css/deck-consumption.css', encoding='utf-8').read() + '\n'
           + open(ROOT + '/lib/css/deck-v2.css', encoding='utf-8').read())
    css = re.sub(r'@font-face\s*\{[^}]*KaTeX[^}]*\}', '', css)
    css = re.sub(r'url\(\s*["\']?(?:https?:)?//[^)]*slid\.es[^)]*\)', 'none', css)
    open(out + '/lib/deck.css', 'w', encoding='utf-8').write(css)
    shutil.copy(ROOT + '/lib/reveal/package/dist/reveal.js', out + '/lib/reveal.js')
    shutil.copy(ROOT + '/lib/reveal/package/dist/plugin/zoom.js', out + '/lib/zoom.js')
    shutil.copy(ROOT + '/lib/reveal/package/LICENSE', out + '/lib/reveal-LICENSE.txt')

    rc = {
        'width': cfg['width'], 'height': cfg['height'], 'margin': cfg['margin'], 'minScale': 0.2,
        'maxScale': 10 if cfg.get('upsizing_enabled', True) else 1,
        'controls': True, 'controlsTutorial': True, 'controlsLayout': 'bottom-right', 'controlsBackArrows': 'faded',
        'progress': True, 'slideNumber': bool(cfg['slide_number']), 'showSlideNumber': 'all',
        'hash': True, 'history': False, 'respondToHashChanges': True, 'jumpToSlide': True,
        'keyboard': True, 'overview': True, 'center': bool(cfg['center']), 'touch': True,
        'loop': bool(cfg['should_loop']), 'rtl': bool(cfg['rtl']),
        'navigationMode': cfg.get('navigation_mode') or 'default', 'shuffle': bool(cfg.get('shuffle')),
        'fragments': True, 'fragmentInURL': True, 'embedded': False, 'help': True, 'pause': False,
        'autoSlide': int(cfg.get('auto_slide_interval') or 0), 'autoSlideStoppable': False,
        'mouseWheel': False, 'previewLinks': False, 'hideInactiveCursor': True, 'hideCursorTime': 5000,
        'transition': cfg['transition'], 'transitionSpeed': 'default',
        'backgroundTransition': cfg['background_transition'],
        'autoAnimate': True, 'autoAnimateDuration': 1, 'autoAnimateEasing': 'ease', 'autoAnimateUnmatched': True,
        'viewDistance': 3, 'mobileViewDistance': 2, 'display': 'block',
    }
    font_links = ''.join('<link rel="stylesheet" href="lib/fonts/%s.css">\n' % f for f in fonts)
    page = (PAGE.replace('@@LANG@@', cfg.get('language') or 'en').replace('@@TITLE@@', HT.escape(cfg['title']))
            .replace('@@OG@@', og).replace('@@FONTS@@', font_links).replace('@@BODY@@', body_class)
            .replace('@@CFG@@', json.dumps(rc)).replace('@@SLIDES@@', slides))
    open(out + '/index.html', 'w', encoding='utf-8').write(page)

    files = os.listdir(out + '/assets')
    size = sum(os.path.getsize(out + '/assets/' + f) for f in files)
    rep = {
        'deck': name, 'slides': slides.count('<section'), 'media_refs': len(mapping), 'files': len(files),
        'expected_files': len(jobs) + len(extra), 'assetsMB': round(size / 1048576, 1),
        'failed': [r for r in res if not r['ok']], 'unresolved_links': sorted(set(unresolved)),
        'leftover_slides_refs': left,
        'external': sorted(set(re.findall(r'(?:src|data-src|poster)="(https?://[^"]+)"', slides))),
        'html_kb': round(len(page) / 1024),
    }
    json.dump(rep, open(ROOT + '/reports/' + name + '.json', 'w'), indent=1)
    print(json.dumps(rep), flush=True)
    return rep


def main():
    prep()
    reports = [build(n) for n in (sys.argv[1:] or list(DECKS))]
    open(ROOT + '/out/index.html', 'w', encoding='utf-8').write(ROOT_INDEX)
    open(ROOT + '/out/.nojekyll', 'w').close()
    bad = [r['deck'] for r in reports
           if r['failed'] or r['files'] != r['expected_files'] or r['leftover_slides_refs'] or r['external'] or not r['slides']]
    if bad:
        sys.exit('Build incomplete for: ' + ', '.join(bad))
    print('ALLDONE', flush=True)


if __name__ == '__main__':
    main()
