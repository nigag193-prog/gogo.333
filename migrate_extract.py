import glob, os, shutil, tarfile, runpy
for arc in glob.glob('/data/*.tar.gz'):
    print('extracting', arc, flush=True)
    with tarfile.open(arc) as t:
        t.extractall('/data')
    os.rename(arc, arc + '.done')
link = os.path.join(os.path.expanduser('~'), 'DiscordAIBuilder')
try:
    os.makedirs(os.path.dirname(link), exist_ok=True)
    if os.path.islink(link) or os.path.exists(link):
        print('link exists', link, flush=True)
    else:
        os.symlink('/data', link)
        print('linked', link, '-> /data', flush=True)
except Exception as e:
    print('link failed', e, flush=True)
    os.environ['HOME'] = '/data'
    link2 = '/data/DiscordAIBuilder'
    if not os.path.lexists(link2):
        os.symlink('/data', link2)
for name in ('.env', 'gemini_keys.txt', 'key_assignments.json'):
    src = os.path.join('/data', name)
    if os.path.exists(src):
        shutil.copy(src, name)
        print('copied', name, flush=True)
print('data files:', sorted(os.listdir('/data')), flush=True)
runpy.run_path('run_bot.py', run_name='__main__')
