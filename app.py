import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import streamlit as st
from main import create_demucs_karaoke, adjust_pitch, get_audio_duration

ROOT = Path(__file__).resolve().parent
PLAYBACKS = Path.home() / 'Music' / 'Playbacks'


def safe_name(title):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '-', title).strip(' .')[:110].rstrip(' .') or 'audio'
    reserved = {'CON', 'PRN', 'AUX', 'NUL'}
    reserved.update(f'COM{i}' for i in range(1, 10))
    reserved.update(f'LPT{i}' for i in range(1, 10))
    if name.split('.')[0].upper() in reserved:
        name = '_' + name
    return name


def output_stem(title, karaoke, pitch, start, end):
    suffix = ' - Karaoke' if karaoke else ' - Audio'
    if pitch:
        suffix += f' ({pitch:+d} semitom' + ('s' if abs(pitch) != 1 else '') + ')'
    if start or end:
        suffix += f' (cortes {start}-{end}s)'
    return safe_name(title) + suffix


def track_already_saved(title, karaoke, pitch, start, end):
    stem = output_stem(title, karaoke, pitch, start, end)
    return (
        (PLAYBACKS / f'{stem}.mp3').exists()
        or any(PLAYBACKS.glob(f'{stem} ([0-9]*).mp3'))
    )


def ffmpeg(args):
    result = subprocess.run(
        ['ffmpeg', '-nostdin', '-y', *map(str, args)],
        capture_output=True,
        encoding='utf-8',
        errors='replace'
    )
    if result.returncode:
        raise RuntimeError(
            'Falha na conversão de áudio: ' + result.stderr[-2000:]
        )


def save_track(source, title, karaoke, pitch, start, end):
    PLAYBACKS.mkdir(parents=True, exist_ok=True)
    stem = output_stem(title, karaoke, pitch, start, end)
    target = PLAYBACKS / (stem + '.mp3')
    i = 2

    while target.exists():
        target = PLAYBACKS / f'{stem} ({i}).mp3'
        i += 1

    shutil.copyfile(source, target)
    return target


def list_library_tracks():
    """Retorna os arquivos de áudio existentes na biblioteca."""
    PLAYBACKS.mkdir(parents=True, exist_ok=True)
    extensions = {'.mp3', '.wav', '.flac', '.m4a', '.aac', '.ogg'}
    return sorted(
        [p for p in PLAYBACKS.iterdir() if p.is_file() and p.suffix.lower() in extensions],
        key=lambda p: p.name.casefold()
    )


def create_preview_path():
    """Cria um caminho temporário exclusivo para uma prévia de áudio."""
    preview_dir = ROOT / '.karaoke_previews'
    preview_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='previa_', suffix='.mp3', dir=preview_dir)
    os.close(fd)
    return Path(name)


def create_pitch_preview(source, semitones):
    """Gera uma prévia com o tom alterado, sem salvar na biblioteca."""
    if semitones == 0:
        raise ValueError('Escolha uma alteração diferente de zero semitons.')

    preview = create_preview_path()

    try:
        with tempfile.TemporaryDirectory(prefix='karaoke_tom_', dir=ROOT) as tmp:
            work = Path(tmp)
            temporary_input = work / ('original' + source.suffix.lower())
            shutil.copy2(source, temporary_input)

            result = adjust_pitch(str(temporary_input), int(semitones))

            if result:
                candidate = Path(result)
                if not candidate.is_absolute():
                    candidate = (Path.cwd() / candidate).resolve()
                if not candidate.is_file():
                    candidate = work / Path(result).name
            else:
                candidates = [
                    p for p in work.iterdir()
                    if p.is_file() and p != temporary_input
                ]
                candidate = candidates[0] if candidates else temporary_input

            if not candidate.is_file():
                raise RuntimeError(
                    'A função de alteração de tom não encontrou o áudio resultante.'
                )

            ffmpeg([
                '-i', str(candidate),
                '-vn', '-codec:a', 'libmp3lame', '-b:a', '320k',
                preview
            ])

        return preview

    except Exception:
        preview.unlink(missing_ok=True)
        raise


def create_trim_preview(source, start_seconds, end_seconds):
    """Gera uma prévia recortada, sem salvar na biblioteca."""
    duration = get_audio_duration(str(source))

    if start_seconds < 0 or end_seconds < 0:
        raise ValueError('Os tempos de corte não podem ser negativos.')

    if start_seconds + end_seconds >= duration:
        raise ValueError('Os cortes precisam deixar algum áudio restante.')

    output_duration = duration - start_seconds - end_seconds
    preview = create_preview_path()

    try:
        ffmpeg([
            '-ss', str(start_seconds),
            '-i', str(source),
            '-t', str(output_duration),
            '-vn', '-codec:a', 'libmp3lame', '-b:a', '320k',
            preview
        ])
        return preview

    except Exception:
        preview.unlink(missing_ok=True)
        raise


def save_preview_version(preview, base_name):
    """Confirma uma prévia e salva uma cópia definitiva na biblioteca."""
    preview = Path(preview)

    if not preview.is_file():
        raise FileNotFoundError('A prévia não está mais disponível. Gere-a novamente.')

    PLAYBACKS.mkdir(parents=True, exist_ok=True)
    stem = safe_name(base_name)
    target = PLAYBACKS / f'{stem}.mp3'
    counter = 2

    while target.exists():
        target = PLAYBACKS / f'{stem} ({counter}).mp3'
        counter += 1

    shutil.copy2(preview, target)
    preview.unlink(missing_ok=True)
    return target


def discard_preview(preview):
    """Apaga uma prévia temporária."""
    if preview:
        Path(preview).unlink(missing_ok=True)


def process_youtube_track(url, title, karaoke, pitch, start, end):
    """Baixa e processa uma faixa isoladamente."""
    with tempfile.TemporaryDirectory(prefix='karaoke_', dir=ROOT) as tmp:
        work = Path(tmp)

        from pytubefix import YouTube

        yt = YouTube(url)

        if not title:
            title = yt.title

        stream = (
            yt.streams
            .filter(only_audio=True)
            .order_by('abr')
            .desc()
            .first()
        )

        if stream is None:
            raise RuntimeError('Nenhuma faixa de áudio encontrada.')

        source = Path(
            stream.download(
                output_path=str(work),
                filename='entrada.mp4'
            )
        )

        args = []

        if start:
            args += ['-ss', str(start)]

        args += ['-i', str(source)]

        if end:
            duration = get_audio_duration(str(source)) - start - end

            if duration <= 0:
                raise ValueError(
                    'Os cortes excedem a duração do áudio.'
                )

            args += ['-t', str(duration)]

        audio = work / 'entrada_processada.mp3'

        ffmpeg([
            *args,
            '-vn',
            '-ab', '320k',
            '-ar', '48000',
            audio
        ])

        output = audio

        if karaoke or pitch:
            script = (
                "import sys; "
                "from main import create_demucs_karaoke, adjust_pitch; "
                "p=sys.argv[1]; "
                "p=create_demucs_karaoke(p, mode='basic') if sys.argv[2]=='1' else p; "
                "p=adjust_pitch(p,int(sys.argv[3])) if int(sys.argv[3]) else p; "
                "from pathlib import Path; "
                "Path('resultado.txt').write_text(str(p),encoding='utf-8')"
            )
            env = dict(os.environ)
            env['PYTHONPATH'] = (
                str(ROOT) + os.pathsep + env.get('PYTHONPATH', '')
            )

            subprocess.run(
                [
                    sys.executable,
                    '-c',
                    script,
                    audio.name,
                    '1' if karaoke else '0',
                    str(pitch)
                ],
                cwd=work,
                env=env,
                check=True
            )

            output = work / Path(
                (work / 'resultado.txt').read_text(encoding='utf-8')
            )

        return save_track(
            output, title, karaoke, pitch, start, end
        )

st.set_page_config(
    page_title='Central de Karaokê',
    page_icon='🎤',
    layout='wide'
)

st.title('Central de Karaokê')
st.caption(f'Biblioteca de áudios: {PLAYBACKS}')

processing_tab, library_tab = st.tabs(['Processamento', 'Biblioteca'])


# ============================================================
# ABA 1: PROCESSAMENTO
# ============================================================

with processing_tab:
    st.info(
        'Crie instrumentais removendo os vocais com Demucs. '
        'Você pode processar músicas do YouTube, playlists ou arquivos locais.'
    )

    mode = st.radio(
        'Origem do áudio',
        ['Link do YouTube', 'Playlist do YouTube', 'Arquivo de áudio'],
        horizontal=True,
        key='processing_mode'
    )

    col1, col2 = st.columns(2)

    with col1:
        karaoke = st.checkbox(
            'Criar karaokê (remover vocais)',
            value=True
        )

    with col2:
        pitch = st.slider(
            'Alteração de tonalidade durante o processamento (semitons)',
            -12, 12, 0,
            help='Zero mantém a tonalidade original.'
        )

    col1, col2 = st.columns(2)

    with col1:
        start = st.number_input(
            'Cortar início (segundos)',
            min_value=0,
            value=0,
            step=1
        )

    with col2:
        end = st.number_input(
            'Cortar final (segundos)',
            min_value=0,
            value=0,
            step=1
        )

    # MODO: UMA MÚSICA

    if mode == 'Link do YouTube':
        url = st.text_input(
            'Link do YouTube',
            placeholder='https://www.youtube.com/watch?v=...'
        )

        if st.button('Iniciar processamento', type='primary'):
            st.session_state.pop('resultado', None)

            if not url.strip():
                st.error('Informe um link do YouTube.')
            else:
                try:
                    with st.spinner('Processando áudio. Aguarde a conclusão.'):
                        target = process_youtube_track(
                            url.strip(), None, karaoke, pitch, start, end
                        )

                    st.session_state['resultado'] = str(target)
                    st.success('Processamento concluído. Arquivo salvo na biblioteca.')

                except Exception as exc:
                    st.error(f'Não foi possível concluir o processamento: {exc}')
                    st.info('Consulte também as mensagens do terminal para identificar a causa.')

    # MODO: PLAYLIST

    elif mode == 'Playlist do YouTube':
        playlist_url = st.text_input(
            'Endereço da playlist',
            placeholder='https://www.youtube.com/playlist?list=...'
        )

        if st.button('Carregar playlist'):
            st.session_state.pop('playlist_items', None)
            st.session_state.pop('playlist_summary', None)

            for key in list(st.session_state.keys()):
                if str(key).startswith('playlist_select_'):
                    del st.session_state[key]

            if not playlist_url.strip():
                st.error('Informe o endereço da playlist.')
            else:
                try:
                    from pytubefix import Playlist, YouTube

                    with st.spinner('Consultando a playlist e identificando as músicas...'):
                        playlist = Playlist(playlist_url.strip())
                        video_urls = list(playlist.video_urls)

                        if not video_urls:
                            raise RuntimeError('Nenhuma música foi encontrada nessa playlist.')

                        items = []

                        for index, video_url in enumerate(video_urls):
                            try:
                                video = YouTube(video_url)
                                title = video.title
                                available = True
                            except Exception:
                                title = f'Vídeo {index + 1}: indisponível ou não foi possível consultar'
                                available = False

                            items.append({
                                'url': video_url,
                                'title': title,
                                'available': available
                            })

                    st.session_state['playlist_items'] = items
                    st.session_state['playlist_title'] = playlist.title or 'Playlist do YouTube'
                    st.success(f'Playlist carregada: {len(items)} itens encontrados.')

                except Exception as exc:
                    st.error(f'Não foi possível carregar a playlist: {exc}')
                    st.info('Confira o endereço e tente novamente. Algumas playlists podem ser privadas ou exigir acesso.')

        items = st.session_state.get('playlist_items', [])

        if items:
            st.subheader(st.session_state.get('playlist_title', 'Músicas encontradas'))

            available_count = sum(1 for item in items if item['available'])

            st.write(
                f'{len(items)} vídeos encontrados. '
                f'{available_count} disponíveis para seleção.'
            )

            button_col1, button_col2 = st.columns(2)

            with button_col1:
                if st.button('Selecionar todas as disponíveis'):
                    for index, item in enumerate(items):
                        st.session_state[f'playlist_select_{index}'] = bool(item['available'])
                    st.rerun()

            with button_col2:
                if st.button('Desmarcar todas'):
                    for index in range(len(items)):
                        st.session_state[f'playlist_select_{index}'] = False
                    st.rerun()

            st.markdown('**Selecione as músicas que deseja transformar em karaokê:**')

            selected_indexes = []

            for index, item in enumerate(items):
                selected = st.checkbox(
                    item['title'],
                    value=item['available'],
                    key=f'playlist_select_{index}',
                    disabled=not item['available']
                )

                if selected and item['available']:
                    selected_indexes.append(index)

            st.write(
                f'{len(selected_indexes)} música(s) selecionada(s) '
                f'de {available_count} disponíveis.'
            )

            if st.button(
                'Processar músicas selecionadas',
                type='primary',
                disabled=not selected_indexes
            ):
                completed, skipped, failures = [], [], []

                progress = st.progress(0)
                status = st.empty()

                for position, index in enumerate(selected_indexes, start=1):
                    item = items[index]
                    title = item['title']

                    status.write(
                        f'Processando {position} de {len(selected_indexes)}: {title}'
                    )

                    try:
                        if track_already_saved(title, karaoke, pitch, start, end):
                            skipped.append(title)
                        else:
                            target = process_youtube_track(
                                item['url'], title, karaoke, pitch, start, end
                            )
                            completed.append(str(target))

                    except Exception as exc:
                        failures.append((title, str(exc)))

                    progress.progress(position / len(selected_indexes))

                st.session_state['playlist_summary'] = {
                    'completed': completed,
                    'skipped': skipped,
                    'failures': failures
                }

                status.write('Fila de processamento finalizada.')

        summary = st.session_state.get('playlist_summary')

        if summary:
            st.subheader('Resultado do processamento em lote')
            st.write(f"Concluídas: {len(summary['completed'])}")
            st.write(f"Já existentes, ignoradas: {len(summary['skipped'])}")
            st.write(f"Com erro: {len(summary['failures'])}")

            if summary['completed']:
                st.success('Arquivos salvos na biblioteca.')
                for filename in summary['completed']:
                    st.text(Path(filename).name)

            if summary['skipped']:
                st.info('Músicas que já estavam na biblioteca e foram ignoradas:')
                for title in summary['skipped']:
                    st.text(title)

            if summary['failures']:
                st.warning('Algumas músicas não puderam ser processadas:')
                for title, error in summary['failures']:
                    st.text(f'{title}: {error}')

    # MODO: ARQUIVO LOCAL

    elif mode == 'Arquivo de áudio':
        uploaded = st.file_uploader(
            'Selecionar arquivo de áudio',
            type=['mp3', 'wav', 'flac', 'm4a', 'aac', 'ogg']
        )

        if st.button('Iniciar processamento', type='primary'):
            st.session_state.pop('resultado', None)

            if uploaded is None:
                st.error('Selecione um arquivo de áudio.')
            else:
                try:
                    with st.spinner('Processando áudio. Aguarde a conclusão.'):
                        with tempfile.TemporaryDirectory(prefix='karaoke_', dir=ROOT) as tmp:
                            work = Path(tmp)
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

                            audio = work / 'entrada_processada.mp3'

                            ffmpeg([
                                *args,
                                '-vn',
                                '-ab', '320k',
                                '-ar', '48000',
                                audio
                            ])

                            output = audio

                            if karaoke or pitch:
                                script = (
                                    "import sys; "
                                    "from main import create_demucs_karaoke, adjust_pitch; "
                                    "p=sys.argv[1]; "
                                    "p=create_demucs_karaoke(p, mode='basic') if sys.argv[2]=='1' else p; "
                                    "p=adjust_pitch(p,int(sys.argv[3])) if int(sys.argv[3]) else p; "
                                    "from pathlib import Path; "
                                    "Path('resultado.txt').write_text(str(p),encoding='utf-8')"
                                )

                                env = dict(os.environ)
                                env['PYTHONPATH'] = str(ROOT) + os.pathsep + env.get('PYTHONPATH', '')

                                subprocess.run(
                                    [
                                        sys.executable,
                                        '-c',
                                        script,
                                        audio.name,
                                        '1' if karaoke else '0',
                                        str(pitch)
                                    ],
                                    cwd=work,
                                    env=env,
                                    check=True
                                )

                                output = work / Path(
                                    (work / 'resultado.txt').read_text(encoding='utf-8')
                                )

                            target = save_track(
                                output, title, karaoke, pitch, start, end
                            )

                            st.session_state['resultado'] = str(target)

                    st.success('Processamento concluído. Arquivo salvo na biblioteca.')

                except Exception as exc:
                    st.error(f'Não foi possível concluir o processamento: {exc}')
                    st.info('Consulte também as mensagens do terminal para identificar a causa.')

    if st.session_state.get('resultado'):
        target = Path(st.session_state['resultado'])

        if target.is_file():
            st.subheader('Resultado')
            st.text(target.name)
            st.audio(target.read_bytes(), format='audio/mp3')

            st.download_button(
                'Baixar áudio',
                target.read_bytes(),
                file_name=target.name,
                mime='audio/mpeg'
            )


# ============================================================
# ABA 2: BIBLIOTECA
# ============================================================

with library_tab:
    st.subheader('Biblioteca de Karaokê')
    st.write('Pesquise, ouça e gerencie os áudios salvos.')

    if st.session_state.get('library_notice'):
        st.success(st.session_state.pop('library_notice'))

    all_tracks = list_library_tracks()

    if not all_tracks:
        st.info('A biblioteca ainda não possui arquivos de áudio.')

    else:
        search_text = st.text_input(
            'Pesquisar música pelo nome',
            key='library_search'
        ).strip().casefold()

        tracks = [
            p for p in all_tracks
            if search_text in p.name.casefold()
        ]

        st.write(
            f'{len(tracks)} de {len(all_tracks)} arquivo(s) encontrado(s).'
        )

        if not tracks:
            st.info('Nenhuma música corresponde à pesquisa.')

        else:
            track_names = [p.name for p in tracks]

            selected_name = st.selectbox(
                'Escolha uma música',
                track_names,
                key='library_track'
            )

            selected_track = PLAYBACKS / selected_name

            if selected_track.is_file():
                try:
                    duration = get_audio_duration(str(selected_track))
                    st.caption(
                        f'Duração: {int(duration // 60)} min '
                        f'{int(duration % 60)} s'
                    )
                except Exception:
                    st.caption('Duração não disponível.')

                st.audio(
                    selected_track.read_bytes(),
                    format=f'audio/{selected_track.suffix.lstrip(".")}'
                )

                action = st.selectbox(
                    'O que deseja fazer com esta música?',
                    [
                        'Selecione uma ação',
                        'Alterar tom',
                        'Recortar',
                        'Renomear',
                        'Excluir'
                    ],
                    key='library_action'
                )

                # AÇÃO: ALTERAR TOM

                if action == 'Alterar tom':
                    semitones = st.slider(
                        'Alteração de tonalidade (semitons)',
                        min_value=-12,
                        max_value=12,
                        value=0,
                        help='Valores negativos diminuem o tom; positivos aumentam.',
                        key='library_pitch'
                    )

                    if semitones == 0:
                        st.caption('Escolha um valor diferente de zero.')

                    if st.button(
                        'Gerar prévia da alteração',
                        type='primary',
                        disabled=(semitones == 0)
                    ):
                        try:
                            with st.spinner(
                                'Alterando o tom e preparando a prévia...'
                            ):
                                preview = create_pitch_preview(
                                    selected_track,
                                    semitones
                                )

                            previous = st.session_state.get('pending_preview')
                            if previous:
                                discard_preview(previous.get('path'))

                            st.session_state['pending_preview'] = {
                                'path': str(preview),
                                'source': selected_track.name,
                                'base_name': safe_name(
                                    f'{selected_track.stem} ({semitones:+d} semitons)'
                                ),
                                'description': (
                                    f'Alteração de tom: {semitones:+d} semitons'
                                )
                            }
                            st.rerun()

                        except Exception as exc:
                            st.error(
                                f'Não foi possível alterar o tom: {exc}'
                            )

                # AÇÃO: RECORTAR

                elif action == 'Recortar':
                    st.write(
                        'Informe quantos segundos deseja remover '
                        'do início e do final.'
                    )

                    cut_col1, cut_col2 = st.columns(2)

                    with cut_col1:
                        cut_start = st.number_input(
                            'Remover do início (segundos)',
                            min_value=0,
                            value=0,
                            step=1,
                            key='library_cut_start'
                        )

                    with cut_col2:
                        cut_end = st.number_input(
                            'Remover do final (segundos)',
                            min_value=0,
                            value=0,
                            step=1,
                            key='library_cut_end'
                        )

                    if st.button(
                        'Gerar prévia do recorte',
                        type='primary',
                        disabled=(cut_start == 0 and cut_end == 0)
                    ):
                        try:
                            with st.spinner(
                                'Recortando áudio e preparando a prévia...'
                            ):
                                preview = create_trim_preview(
                                    selected_track,
                                    cut_start,
                                    cut_end
                                )

                            previous = st.session_state.get('pending_preview')
                            if previous:
                                discard_preview(previous.get('path'))

                            st.session_state['pending_preview'] = {
                                'path': str(preview),
                                'source': selected_track.name,
                                'base_name': safe_name(
                                    f'{selected_track.stem} (corte {cut_start}s-{cut_end}s)'
                                ),
                                'description': (
                                    f'Recorte: início -{cut_start}s, final -{cut_end}s'
                                )
                            }
                            st.rerun()

                        except Exception as exc:
                            st.error(
                                f'Não foi possível recortar o áudio: {exc}'
                            )

                # AÇÃO: RENOMEAR

                elif action == 'Renomear':
                    new_name = st.text_input(
                        'Novo nome, sem extensão',
                        value=selected_track.stem,
                        key=f'library_rename_text_{selected_track.name}'
                    )

                    if st.button(
                        'Renomear arquivo',
                        type='primary',
                        key=f'library_rename_button_{selected_track.name}'
                    ):
                        if not new_name.strip():
                            st.error('Digite um nome válido.')

                        else:
                            clean_name = safe_name(new_name.strip())

                            destination = selected_track.with_name(
                                clean_name + selected_track.suffix
                            )

                            if destination.exists() and destination != selected_track:
                                st.error('Já existe um arquivo com esse nome.')

                            else:
                                selected_track.rename(destination)
                                st.success('Arquivo renomeado.')
                                st.rerun()

                # AÇÃO: EXCLUIR

                elif action == 'Excluir':
                    st.warning(
                        'A exclusão é permanente. O arquivo não poderá '
                        'ser recuperado pela aplicação.'
                    )

                    confirm_delete = st.checkbox(
                        'Confirmo que desejo excluir este arquivo permanentemente.',
                        key=f'library_confirm_delete_{selected_track.name}'
                    )

                    if st.button(
                        'Excluir música selecionada',
                        type='primary',
                        disabled=not confirm_delete,
                        key=f'library_delete_button_{selected_track.name}'
                    ):
                        try:
                            selected_track.unlink()
                            st.success('Arquivo excluído da biblioteca.')
                            st.rerun()

                        except Exception as exc:
                            st.error(
                                f'Não foi possível excluir o arquivo: {exc}'
                            )

                # PRÉVIA DE UMA EDIÇÃO PENDENTE

                pending = st.session_state.get('pending_preview')

                if pending and pending.get('source') == selected_track.name:
                    preview_path = Path(pending.get('path', ''))

                    st.divider()
                    st.subheader('Ouvir e aprovar a nova versão')
                    st.write(pending.get('description', 'Prévia da edição'))

                    if preview_path.is_file():
                        st.audio(
                            preview_path.read_bytes(),
                            format='audio/mp3'
                        )

                        keep_col, discard_col = st.columns(2)

                        with keep_col:
                            if st.button(
                                'Manter versão',
                                type='primary',
                                key=f'keep_preview_{selected_track.name}'
                            ):
                                try:
                                    saved = save_preview_version(
                                        preview_path,
                                        pending['base_name']
                                    )
                                    st.session_state.pop('pending_preview', None)
                                    st.session_state['library_notice'] = (
                                        f'Versão salva na biblioteca: {saved.name}'
                                    )
                                    st.rerun()

                                except Exception as exc:
                                    st.error(
                                        f'Não foi possível salvar a versão: {exc}'
                                    )

                        with discard_col:
                            if st.button(
                                'Descartar versão',
                                key=f'discard_preview_{selected_track.name}'
                            ):
                                discard_preview(preview_path)
                                st.session_state.pop('pending_preview', None)
                                st.session_state['library_notice'] = (
                                    'Prévia descartada. O arquivo original foi mantido.'
                                )
                                st.rerun()

                    else:
                        st.warning(
                            'O arquivo temporário da prévia não foi encontrado. '
                            'Gere a prévia novamente.'
                        )
                        if st.button(
                            'Fechar prévia indisponível',
                            key=f'close_preview_{selected_track.name}'
                        ):
                            st.session_state.pop('pending_preview', None)
                            st.rerun()


st.markdown('---')

st.caption(
    'AI Karaoke Maker • Demucs • '
    'Use áudios que você tenha autorização para processar.'
)