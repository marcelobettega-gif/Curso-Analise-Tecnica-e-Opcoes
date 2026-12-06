"""Fallback de transcrições por interfaces públicas, sem contornar restrições."""
import re
from time import monotonic, sleep
from urllib.parse import urlsplit
import transcrever_tubetranscript as base

PROVEDORES = [
    ("tubetranscript.com", "https://tubetranscript.com/", None, None),
    ("2outube.com", "https://2outube.com/", None, None),
    ("youtubetotranscript.com", "https://youtubetotranscript.com/", r"Paste YouTube URL here", r"^Get Free Transcript$"),
    ("youtube-transcript.io", "https://www.youtube-transcript.io/", r"Paste your Youtube video link here", r"^Extract transcript$"),
    ("youtube-transcript.ai", "https://youtube-transcript.ai/", r"Paste YouTube URL or video ID", r"^Get Transcript$"),
    ("yytranscript.ai", "https://yytranscript.ai/", r"(paste|enter).*(url|link|video)", r"^(get|generate|extract|fetch) (the )?transcript$"),
]

RESTRICAO = re.compile(r"daily (limit|quota) (reached|exceeded)|(?:limit|quota) (?:has been )?(?:reached|exceeded)|(?:out of|no more|insufficient) (?:credits|tokens)|upgrade to (?:continue|unlock)|(?:sign|log) in to (?:continue|unlock|download|view)|verify (?:that )?you(?:'re| are) human|access denied|too many requests|install (?:our|the) (?:browser )?extension (?:to|for)", re.I)
PREVIA = re.compile(r"(?:transcript preview|preview only|partial transcript|unlock (?:the )?full transcript|(?:get|download|read) the full (?:version|transcript) (?:by|with|[-–—])|showing (?:only )?the first \d+ (?:seconds|minutes|lines)|\[truncated\])", re.I)
ERRO = re.compile(r"^(?:error[: ]|no (?:transcript|captions|subtitles)|transcript (?:not found|unavailable)|video (?:unavailable|private)|failed to|something went wrong)", re.I)


class RestricaoDoServico(Exception):
    pass


def validar(texto):
    texto = texto.strip()
    if (len(texto.split()) < 20 or "\0" in texto or
            re.match(r"^\s*(?:<!doctype|<html\b|[{[]\s*[\x22])", texto, re.I)
            or ERRO.match(texto) or PREVIA.search(texto) or RESTRICAO.search(texto)):
        raise ValueError("Exportação vazia, curta, parcial ou não identificada como transcrição.")
    return texto + "\n"


def visivel(loc):
    for item in loc.all()[:30]:
        if item.is_visible() and item.is_enabled():
            return item
    return None


def controle(pagina, regex):
    expressao = re.compile(regex, re.I)
    for role in ("button", "link", "menuitem", "option"):
        item = visivel(pagina.get_by_role(role, name=expressao))
        if item is not None:
            return item
    return None


def checar_resposta(resposta, pagina, dominio):
    host = urlsplit(pagina.url).hostname or ""
    if host != dominio and not host.endswith("." + dominio):
        raise RestricaoDoServico("Redirecionamento para outro domínio.")
    if resposta is not None and resposta.status in (401, 403, 429):
        raise RestricaoDoServico(f"HTTP {resposta.status}; serviço indisponível nesta execução.")
    if resposta is not None and not resposta.ok:
        raise ValueError(f"HTTP {resposta.status}.")


def checar_pagina(pagina):
    for item in pagina.get_by_role("dialog").all():
        if item.is_visible():
            msg = item.inner_text(timeout=2000)
            if RESTRICAO.search(msg) or re.search(r"sign in|log in|captcha|subscription|upgrade", msg, re.I):
                raise RestricaoDoServico("Serviço exige login, verificação ou assinatura.")
    if re.search(r"access denied|just a moment|attention required|too many requests", pagina.title(), re.I):
        raise RestricaoDoServico("Página de bloqueio ou verificação.")
    corpo = pagina.locator("body").inner_text(timeout=5000)
    if RESTRICAO.search(corpo):
        raise RestricaoDoServico("Limite, autenticação ou restrição informada pelo serviço.")
    if PREVIA.search(corpo):
        raise ValueError("A página informa que a transcrição está incompleta.")
    return corpo


def exportar(pagina, prazo, TimeoutError):
    while monotonic() < prazo:
        checar_pagina(pagina)
        txt = controle(pagina, r"^(?:download(?: as)? |export(?: as)? |save(?: as)? )?(?:\.?txt|plain text|text file)(?: \(\.txt\))?$")
        menu = controle(pagina, r"^(?:download(?: transcript)?|export(?: transcript)?|download options)$")
        if txt is None and menu is not None:
            # Alguns sites baixam diretamente; outros exibem opções.
            try:
                with pagina.expect_download(timeout=2500) as evento:
                    menu.click(timeout=4000)
                download = evento.value
                if not download.suggested_filename.lower().endswith(".txt"):
                    raise ValueError("Exportação não é TXT.")
                return validar(base.ler_txt(download.path()))
            except TimeoutError:
                txt = controle(pagina, r"^(?:download(?: as)? |export(?: as)? |save(?: as)? )?(?:\.?txt|plain text|text file)(?: \(\.txt\))?$")
        if txt is not None:
            try:
                with pagina.expect_download(timeout=12000) as evento:
                    txt.click(timeout=4000)
                download = evento.value
                if not download.suggested_filename.lower().endswith(".txt"):
                    raise ValueError("Exportação não é TXT.")
                return validar(base.ler_txt(download.path()))
            except TimeoutError:
                pass
        copiar = controle(pagina, r"^(?:copy (?:full )?transcript|copy (?:all )?text|copy transcript to clipboard|copy all|copy)$")
        if copiar is not None:
            # Ler apenas o conteúdo da área de transferência após o botão público.
            origin = "{0.scheme}://{0.netloc}".format(urlsplit(pagina.url))
            pagina.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
            pagina.evaluate("navigator.clipboard.writeText('')")
            copiar.click(timeout=4000)
            pagina.wait_for_timeout(500)
            texto = pagina.evaluate("navigator.clipboard.readText()")
            return validar(texto)
        pagina.wait_for_timeout(1200)
    raise ValueError("Nenhum controle de exportação integral identificado no prazo.")


def baixar_alternativo(pagina, video, provedor, timeout, TimeoutError):
    dominio, inicio, placeholder, botao = provedor
    url = f"https://2outube.com/watch?v={video.id}" if dominio == "2outube.com" else inicio
    resposta = pagina.goto(url, wait_until="domcontentloaded", timeout=25000)
    checar_resposta(resposta, pagina, dominio)
    if placeholder:
        campo = pagina.get_by_placeholder(re.compile(placeholder, re.I)).first
        campo.fill(video.url_do_formulario, timeout=12000)
        pagina.get_by_role("button", name=re.compile(botao, re.I)).first.click(timeout=12000)
        pagina.wait_for_timeout(1500)
        checar_resposta(None, pagina, dominio)
    return exportar(pagina, monotonic() + min(timeout, 65), TimeoutError)


def registrar(pasta, video, provedor):
    destino = pasta / "fontes.tsv"
    linhas = destino.read_text(encoding="utf-8").splitlines() if destino.exists() else ["arquivo\tservico\turl"]
    prefixo = video.arquivo + "\t"
    linhas = [l for l in linhas if not l.startswith(prefixo)]
    linhas.append(f"{video.arquivo}\t{provedor}\t{video.url}")
    base.salvar_txt(destino, "\n".join(linhas) + "\n")


def executar_lote(videos, pasta, timeout, erros, *, perfil, headless):
    from playwright.sync_api import Error, TimeoutError, sync_playwright
    pendentes = [v for v in videos if base.transcricao_salva(pasta / "individuais" / v.arquivo) is None]
    if not pendentes:
        return None
    suspensos = {}
    with sync_playwright() as pw:
        contexto = pw.chromium.launch_persistent_context(str(perfil), headless=headless, accept_downloads=True)
        try:
            for video in pendentes:
                falhas = []
                print(f"[{video.numero:03d}] {video.url}", flush=True)
                for provedor in PROVEDORES:
                    dominio = provedor[0]
                    if dominio in suspensos:
                        falhas.append(f"{dominio}: suspenso ({suspensos[dominio]})")
                        continue
                    pagina = contexto.new_page()
                    try:
                        print(f"  Tentando {dominio}", flush=True)
                        if dominio == "tubetranscript.com":
                            texto = validar(base.baixar_transcricao(pagina, video, min(timeout, 90), TimeoutError))
                        else:
                            texto = baixar_alternativo(pagina, video, provedor, timeout, TimeoutError)
                        base.salvar_txt(pasta / "individuais" / video.arquivo, texto)
                        registrar(pasta, video, dominio)
                        print(f"  Salvo em individuais/{video.arquivo} via {dominio}", flush=True)
                        break
                    except (base.PausaNoLote, RestricaoDoServico) as exc:
                        motivo = str(exc).split("\n")[0][:250]
                        suspensos[dominio] = motivo
                        falhas.append(f"{dominio}: {motivo}")
                    except (base.TranscricaoIndisponivel, ValueError, Error) as exc:
                        motivo = str(exc).split("\n")[0][:250]
                        falhas.append(f"{dominio}: {motivo}")
                    finally:
                        pagina.close()
                    sleep(3)
                else:
                    erros[video.numero] = " ; ".join(falhas)
                    print(f"  Pendente: {erros[video.numero]}", flush=True)
                sleep(3)
        finally:
            contexto.close()
    return None


compilar_original = base.compilar
def compilar(videos, pasta, erros, pausa=None):
    total = compilar_original(videos, pasta, erros, pausa)
    destino = pasta / "transcricoes_compiladas.txt"
    texto = destino.read_text(encoding="utf-8")
    base.salvar_txt(destino, texto.replace("Transcrições do YouTube — TubeTranscript", "Transcrições do YouTube — múltiplas fontes", 1))
    return total


if __name__ == "__main__":
    base.executar_lote = executar_lote
    base.compilar = compilar
    raise SystemExit(base.main())
