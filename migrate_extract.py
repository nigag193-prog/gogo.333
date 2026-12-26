import glob, os, shutil, tarfile, runpy
for arc in glob.glob('/data/*.tar.gz'):
    print('extracting', arc, flush=True)
    with tarfile.open(arc) as t:
        t.extractall('/data')
    os.rename(arc, arc + '.done')
if os.path.exists('/data/.env'):
    shutil.copy('/data/.env', '.env')
    print('env copied', flush=True)
print('data files:', sorted(os.listdir('/data')), flush=True)
runpy.run_path('run_bot.py', run_name='__main__')
