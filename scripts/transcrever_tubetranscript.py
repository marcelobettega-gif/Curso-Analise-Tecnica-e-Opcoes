import argparse
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from time import sleep
from urllib.parse import parse_qs, urlsplit


SITE = "https://tubetranscript.com/"
RAIZ_REPOSITORIO = Path(__file__).resolve().parents[1]
LOTE_PENDENTE = 10

ESTADO_DA_PAGINA = r"""
() => {
    const painel = document.querySelector('#main-transcript');
    const titulos = [...(painel?.querySelectorAll('h2, h3, h4') ?? [])];
    const avisoDePrevia = titulos.some(titulo =>
        titulo.getClientRects().length && /want more transcripts\?/i.test(titulo.innerText)
    );
    const download = painel?.querySelector('#extractDropdown');
    if (download?.getClientRects().length && !download.disabled) {
        return {tipo: 'download'};
    }
    const texto = painel?.innerText.trim() ?? '';
    const pedeExtensao = /get the full version\s*[-–—]?\s*install our browser extension/i.test(texto);
    if (avisoDePrevia || pedeExtensao) {
        return {tipo: 'pausa', mensagem: 'O TubeTranscript exibiu uma prévia e solicitou a extensão.'};
    }
    const titulo = document.title.trim();
    if (/^(just a moment|attention required|access denied|too many requests|403|429)/i.test(titulo)) {
        return {tipo: 'pausa', mensagem: `Aviso do navegador: ${titulo}`};
    }
    if (/^(no (transcript|captions|subtitles)|transcript (not (found|available)|unavailable)|failed to|something went wrong|error[ :]|this video is (unavailable|private))/i.test(texto)) {
        return {tipo: 'indisponivel', mensagem: texto.split('\n')[0].slice(0, 200)};
    }
    return null;
}
"""


@dataclass(frozen=True)
class Video:
    numero: int
    url: str
    id: str

    @property
    def arquivo(self):
        return f"{self.numero:03d}_{self.id}.txt"

    @property
    def url_do_formulario(self):
        if urlsplit(self.url).path.startswith("/live/"):
            return f"https://www.youtube.com/watch?v={self.id}"
        return self.url


class PausaNoLote(Exception):
    pass


class TranscricaoIndisponivel(Exception):
    pass


def carregar_videos(texto):
    videos = []
    for linha in texto.splitlines():
        url = linha.strip()
        if not url or url.startswith("#"):
            continue
        partes = urlsplit(url)
        caminho = partes.path.strip("/").split("/")
        video_id = ""
        if partes.scheme in ("http", "https"):
            if partes.hostname == "youtu.be" and len(caminho) == 1:
                video_id = caminho[0]
            elif partes.hostname in ("youtube.com", "www.youtube.com", "m.youtube.com"):
                if caminho == ["watch"]:
                    video_id = parse_qs(partes.query).get("v", [""])[0]
                elif len(caminho) == 2 and caminho[0] in ("live", "shorts", "embed"):
                    video_id = caminho[1]
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            raise ValueError(f"Link de vídeo inválido na posição {len(videos) + 1}: {url}")
        videos.append(Video(len(videos) + 1, url, video_id))
    if not videos:
        raise ValueError("A lista de links está vazia.")
    return videos


def ler_txt(caminho):
    texto = caminho.read_text(encoding="utf-8-sig")
    if not texto.strip() or "\0" in texto or re.match(r"\s*(?:<!doctype\s+html|<html\b)", texto, re.I):
        raise ValueError("O arquivo recebido não é um TXT de transcrição válido.")
    return texto


def salvar_txt(destino, texto):
    temporario = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=destino.parent, delete=False
        ) as arquivo:
            temporario = Path(arquivo.name)
            arquivo.write(texto)
        os.replace(temporario, destino)
    finally:
        if temporario is not None:
            temporario.unlink(missing_ok=True)


def transcricao_salva(destino):
    try:
        return ler_txt(destino)
    except (FileNotFoundError, ValueError):
        return None


def baixar_transcricao(pagina, video, timeout, erro_de_timeout):
    resposta = pagina.goto(SITE, wait_until="domcontentloaded", timeout=25000)
    if resposta is not None and not resposta.ok:
        raise PausaNoLote(f"A página inicial respondeu com HTTP {resposta.status}.")

    try:
        pagina.locator("#documentUrl").fill(video.url_do_formulario, timeout=12000)
        pagina.get_by_role("button", name="Generate Transcript", exact=True).click(timeout=12000)
        pagina.wait_for_url(
            lambda url: urlsplit(url).hostname in ("tubetranscript.com", "www.tubetranscript.com")
            and parse_qs(urlsplit(url).query).get("v") == [video.id],
            wait_until="domcontentloaded",
            timeout=20000,
        )
    except erro_de_timeout as erro:
        raise PausaNoLote("O formulário não abriu a página do vídeo no tempo esperado.") from erro

    try:
        estado = pagina.wait_for_function(ESTADO_DA_PAGINA, timeout=timeout * 1000).json_value()
    except erro_de_timeout as erro:
        raise TranscricaoIndisponivel(f"O site não liberou o TXT em {timeout} segundos.") from erro
    if estado["tipo"] == "pausa":
        raise PausaNoLote(estado["mensagem"])
    if estado["tipo"] == "indisponivel":
        raise TranscricaoIndisponivel(estado["mensagem"])

    painel = pagina.get_by_role("tabpanel", name="Transcript", exact=True)
    try:
        painel.get_by_role("button", name="Download", exact=True).click(timeout=10000)
        with pagina.expect_download(timeout=20000) as evento:
            painel.get_by_role("button", name="TXT", exact=True).click(timeout=10000)
        return ler_txt(evento.value.path())
    except erro_de_timeout as erro:
        raise TranscricaoIndisponivel("O TubeTranscript não concluiu o download do TXT.") from erro


def executar_lote(videos, pasta, timeout, erros, *, perfil, headless):
    pendentes = [video for video in videos if transcricao_salva(pasta / "individuais" / video.arquivo) is None]
    if not pendentes:
        return None

    try:
        from playwright.sync_api import Error, TimeoutError, sync_playwright
    except ModuleNotFoundError:
        return "Instale o Playwright com python -m pip install -r requirements.txt."

    with sync_playwright() as playwright:
        try:
            contexto = playwright.chromium.launch_persistent_context(
                str(perfil), headless=headless, accept_downloads=True
            )
        except Error as erro:
            detalhe = str(erro).partition("\n")[0]
            return f"Erro ao abrir o Chromium. {detalhe}"

        try:
            pagina = contexto.pages[0] if contexto.pages else contexto.new_page()
            for tentativa, video in enumerate(pendentes):
                if tentativa:
                    sleep(3)
                print(f"[{video.numero:03d}] {video.url}", flush=True)
                try:
                    texto = baixar_transcricao(pagina, video, timeout, TimeoutError)
                    salvar_txt(pasta / "individuais" / video.arquivo, texto)
                except (TranscricaoIndisponivel, ValueError) as erro:
                    erros[video.numero] = str(erro)
                    print(f"  Pendente. {erro}", flush=True)
                    continue
                except (PausaNoLote, Error) as erro:
                    motivo = str(erro).partition("\n")[0] or "O navegador interrompeu a execução."
                    erros[video.numero] = motivo
                    return motivo
                print(f"  Salvo em individuais/{video.arquivo}", flush=True)
        finally:
            contexto.close()
    return None


def compilar(videos, pasta, erros, pausa=None):
    secoes = []
    pendencias = []
    for video in videos:
        texto = transcricao_salva(pasta / "individuais" / video.arquivo)
        if texto is None:
            motivo = erros.get(video.numero, "Aguardando TXT.")
            pendencias.append(f"{video.numero:03d} | {video.url} | {video.arquivo} | {motivo}")
            texto = f"[PENDENTE] {motivo}"
        secoes.append(f"=== VÍDEO {video.numero:03d} DE {len(videos):03d} ===\n{video.url}\n\n{texto.rstrip()}\n")

    concluidos = len(videos) - len(pendencias)
    total = f"{concluidos} de {len(videos)} transcrições disponíveis."
    titulo = "Transcrições do YouTube — TubeTranscript"
    salvar_txt(pasta / "transcricoes_compiladas.txt", f"{titulo}\n{total}\n\n" + "\n".join(secoes))
    relatorio = [total]
    if pausa:
        relatorio.append(f"Lote pausado. {pausa}")
    relatorio.extend(pendencias)
    salvar_txt(pasta / "pendencias.txt", "\n".join(relatorio) + "\n")
    return concluidos


def main():
    parser = argparse.ArgumentParser(description="Baixa e compila os TXT do TubeTranscript em ordem.")
    parser.add_argument("--limite", type=int, help="Tenta apenas os primeiros N vídeos da lista.")
    parser.add_argument("--timeout", type=int, default=150, help="Segundos para gerar cada TXT (padrão: 150).")
    parser.add_argument("--links", type=Path, default=RAIZ_REPOSITORIO / "links.txt")
    parser.add_argument("--saida", type=Path, default=RAIZ_REPOSITORIO / "transcricoes")
    parser.add_argument("--perfil", type=Path, help="Pasta do perfil do Chromium.")
    parser.add_argument("--headless", action="store_true", help="Executa o navegador sem janela.")
    parser.add_argument("--compilar-apenas", action="store_true", help="Reúne os TXT já salvos sem abrir o site.")
    args = parser.parse_args()
    if args.timeout < 1 or (args.limite is not None and args.limite < 1):
        parser.error("Informe valores positivos para --limite e --timeout.")
    try:
        videos = carregar_videos(args.links.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as erro:
        parser.error(str(erro))
    pasta = args.saida.resolve()
    perfil = args.perfil.resolve() if args.perfil else pasta / ".perfil_playwright"
    (pasta / "individuais").mkdir(parents=True, exist_ok=True)

    erros = {}
    pausa = None
    try:
        if not args.compilar_apenas:
            pausa = executar_lote(
                videos[:args.limite], pasta, args.timeout, erros, perfil=perfil, headless=args.headless
            )
    except KeyboardInterrupt:
        pausa = "Execução interrompida."
    finally:
        concluidos = compilar(videos, pasta, erros, pausa)

    if pausa:
        print(f"Lote pausado. {pausa}", flush=True)
    print(f"{concluidos}/{len(videos)} disponíveis. Arquivos em {pasta}", flush=True)
    return 0 if concluidos == len(videos) else LOTE_PENDENTE


if __name__ == "__main__":
    raise SystemExit(main())
