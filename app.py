import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import streamlit as st
from main import create_demucs_karaoke, adjust_pitch, get_audio_duration

ROOT = Path(__file__).resolve().parent
PLAYBACKS = Path.home() / 'Music' / 'Playbacks'

def safe_name(title):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '-', title).strip(' .')[:110].rstrip(' .') or 'audio'
    if name.split('.')[0].upper() in {'CON','PRN','AUX','NUL', *(f'COM{i}' for i in range(1,10)), *(f'LPT{i}' for i in range(1,10))}:
        name = '_' + name
    return name

def ffmpeg(args):
    result = subprocess.run(['ffmpeg', '-nostdin', '-y', *map(str,args)], capture_output=True, encoding='utf-8', errors='replace')
    if result.returncode:
        raise RuntimeError('Falha na conversão de áudio: ' + result.stderr[-2000:])

def save_track(source, title, karaoke, pitch, start, end):
    PLAYBACKS.mkdir(parents=True, exist_ok=True)
    suffix = ' - Karaoke' if karaoke else ' - Audio'
    if pitch:
        suffix += f' ({pitch:+d} semitom' + ('s' if abs(pitch)!=1 else '') + ')'
    if start or end:
        suffix += f' (cortes {start}-{end}s)'
    stem = safe_name(title) + suffix
    target = PLAYBACKS / (stem + '.mp3')
    i = 2
    while target.exists():
        target = PLAYBACKS / f'{stem} ({i}).mp3'
        i += 1
    shutil.copyfile(source, target)
    return target

st.set_page_config(page_title='Central de Karaokê', page_icon='🎤', layout='wide')
st.title('Central de Karaokê')
st.info('Remoção de vocais com Demucs. Os arquivos são processados no seu computador.')
st.caption(f'Pasta de salvamento: {PLAYBACKS}')
mode = st.radio('Origem do áudio', ['Link do YouTube', 'Arquivo de áudio'], horizontal=True)
col1, col2 = st.columns(2)
with col1:
    karaoke = st.checkbox('Criar karaokê (remover vocais)', value=True)
with col2:
    pitch = st.slider('Alteração de tonalidade (semitons)', -12, 12, 0, help='Zero mantém a tonalidade original.')
col1, col2 = st.columns(2)
with col1:
    start = st.number_input('Cortar início (segundos)', min_value=0, value=0, step=1)
with col2:
    end = st.number_input('Cortar final (segundos)', min_value=0, value=0, step=1)
url = None
uploaded = None
if mode == 'Link do YouTube':
    url = st.text_input('Link do YouTube', placeholder='https://www.youtube.com/watch?v=...')
else:
    uploaded = st.file_uploader('Selecionar arquivo de áudio', type=['mp3','wav','flac','m4a','aac','ogg'])
if st.button('Iniciar processamento', type='primary'):
    st.session_state.pop('resultado', None)
    if not (url or uploaded is not None):
        st.error('Informe um link ou selecione um arquivo.')
    else:
        try:
            with st.spinner('Processando áudio. Aguarde a conclusão.'):
                # Unique relative filename keeps the original Demucs output convention.
                with tempfile.TemporaryDirectory(prefix='karaoke_', dir=ROOT) as tmp:
                    work = Path(tmp)
                    if url:
                        from pytubefix import YouTube
                        yt = YouTube(url.strip())
                        title = yt.title
                        stream = yt.streams.filter(only_audio=True).order_by('abr').desc().first()
                        if stream is None:
                            raise RuntimeError('Nenhuma faixa de áudio encontrada.')
                        source = Path(stream.download(output_path=str(work), filename='entrada.mp4'))
                    else:
                        title = Path(uploaded.name).stem
                        source = work / ('entrada' + Path(uploaded.name).suffix.lower())
                        source.write_bytes(uploaded.getvalue())
                    args = []
                    if start:
                        args += ['-ss', str(start)]
                    args += ['-i', str(source)]
                    if end:
                        duration = get_audio_duration(str(source)) - start - end
                        if duration <= 0:
                            raise ValueError('Os cortes excedem a duração do áudio.')
                        args += ['-t', str(duration)]
                    # Demucs in main.py expects output relative to the input directory.
                    # Run the existing function in an isolated child process with cwd=work.
                    audio = work / 'entrada_processada.mp3'
                    ffmpeg([*args, '-vn', '-ab', '320k', '-ar', '48000', audio])
                    output = audio
                    if karaoke or pitch:
                        import sys
                        script = "import sys; from main import create_demucs_karaoke, adjust_pitch; p=sys.argv[1]; p=create_demucs_karaoke(p, mode='basic') if sys.argv[2]=='1' else p; p=adjust_pitch(p,int(sys.argv[3])) if int(sys.argv[3]) else p; from pathlib import Path; Path('resultado.txt').write_text(p,encoding='utf-8')"
                        env = dict(os.environ)
                        env['PYTHONPATH'] = str(ROOT) + os.pathsep + env.get('PYTHONPATH','')
                        subprocess.run([sys.executable, '-c', script, audio.name, '1' if karaoke else '0', str(pitch)], cwd=work, env=env, check=True)
                        output = work / (work / 'resultado.txt').read_text(encoding='utf-8')
                    target = save_track(output, title, karaoke, pitch, start, end)
                    st.session_state['resultado'] = str(target)
        except Exception as exc:
            st.error(f'Não foi possível concluir o processamento: {exc}')
            st.info('Consulte também as mensagens do terminal para identificar a causa.')
if st.session_state.get('resultado'):
    target = Path(st.session_state['resultado'])
    if target.is_file():
        st.success('Processamento concluído. Arquivo salvo automaticamente.')
        st.subheader('Resultado')
        st.text(target.name)
        st.caption(str(target))
        data = target.read_bytes()
        st.audio(data, format='audio/mp3')
        st.download_button('Baixar áudio', data, file_name=target.name, mime='audio/mpeg')
st.markdown('---')
st.caption('AI Karaoke Maker • Demucs • Use áudios que você tenha autorização para processar.')
