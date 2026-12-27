"""Onde os filmes passam em São Paulo.

Duas fontes, sem IA nesta etapa:
  1. AdoroCinema: o que está em cartaz hoje em cada sala (página pública de
     cada cinema). Rodando todo dia, mostra em quais salas o filme está.
  2. Aba "sessoes" da planilha: sessões com data e hora de salas de
     repertório (Cinemateca, CCSP, IMS, CineSesc…), preenchida duas vezes por
     semana por uma tarefa agendada do Claude.
Os dois casam os títulos com o TMDB pelo título original, ano e diretor.
"""
import datetime as dt
import os
import re
import sys
import unicodedata

import requests
from bs4 import BeautifulSoup

ADORO = "https://www.adorocinema.com"
CIDADE_SP = "/programacao/cinema/cidade-298363/"
UA = {"User-Agent": "Mozilla/5.0 (caderno-cultural; uso pessoal)",
      "Accept-Language": "pt-BR,pt;q=0.9"}


def _norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _html(caminho, amostra=None):
    r = requests.get(ADORO + caminho, headers=UA, timeout=30)
    r.raise_for_status()
    if amostra is not None:
        amostra.write_text(r.text, encoding="utf-8")
    return BeautifulSoup(r.text, "html.parser")


# ---------- 1. AdoroCinema: lista de salas e "em cartaz" ----------

def listar_salas(cache):
    """Nome e código de todas as salas da cidade (renovado a cada 30 dias)."""
    c = cache.get("salas_sp")
    if c and (dt.date.today() - dt.date.fromisoformat(c["em"])).days < 30 and c["salas"]:
        return c["salas"]
    salas = {}
    for pagina in range(1, 10):
        sopa = _html(f"{CIDADE_SP}?page={pagina}")
        novos = 0
        for a in sopa.find_all("a", href=re.compile(r"/programacao/cinema-([A-Z]\d+)/")):
            cod = re.search(r"cinema-([A-Z]\d+)", a["href"]).group(1)
            nome = a.get_text(" ", strip=True)
            if nome and cod not in salas:
                salas[cod] = nome
                novos += 1
        if not novos:
            break
    cache["salas_sp"] = {"em": dt.date.today().isoformat(), "salas": salas}
    return salas


def _cartoes(sopa):
    """Blocos de filme na página de uma sala (tolerante a mudanças de layout)."""
    links = sopa.find_all("a", href=re.compile(r"/filmes/filme-\d+/"))
    vistos, blocos = set(), []
    for a in links:
        bloco = a
        for _ in range(8):  # sobe até o contêiner que tem os horários
            bloco = bloco.parent
            if bloco is None:
                break
            if re.search(r"\b\d{1,2}:\d{2}\b", bloco.get_text(" ")):
                break
        if bloco is None:
            continue
        fid = re.search(r"filme-(\d+)", a["href"]).group(1)
        if fid in vistos:
            continue
        vistos.add(fid)
        blocos.append((fid, a, bloco))
    return blocos


def _campo(texto, rotulo):
    m = re.search(rotulo + r"\s*:?\s*(.+?)(?:\s{2,}|\n|Elenco|Título original|Direção|Gênero|Nacionalidade|$)", texto)
    return m.group(1).strip() if m else ""


def em_cartaz(cfg, cache, pasta_amostras):
    """Filmes em cartaz hoje nas salas escolhidas. Retorna lista de dicts."""
    nomes = [n.lower() for n in cfg.get("salas", {}).get("adorocinema", [])]
    if not nomes:
        return [], []
    avisos = []
    try:
        salas = listar_salas(cache)
    except Exception as e:
        return [], [f"lista de salas do AdoroCinema: {e}"]
    escolhidas = {cod: nome for cod, nome in salas.items() if any(n in nome.lower() for n in nomes)}
    if not escolhidas:
        avisos.append("nenhuma sala da lista encontrada no AdoroCinema")
    filmes = []
    for i, (cod, nome) in enumerate(sorted(escolhidas.items())):
        try:
            sopa = _html(f"/programacao/cinema-{cod}/")
            blocos = _cartoes(sopa)
            amostra = pasta_amostras / "adorocinema_sala.html"
            if not blocos or not amostra.exists():
                # guarda uma cópia da página para ajustar o leitor se o site mudar
                amostra.write_text(str(sopa), encoding="utf-8")
            if not blocos:
                avisos.append(f"{nome}: nenhum filme reconhecido na página")
            for fid, a, bloco in blocos:
                texto = bloco.get_text("\n", strip=True)
                horas = sorted(set(re.findall(r"\b(\d{1,2}:\d{2})\b", texto)))
                filmes.append({
                    "sala": nome, "adoro_id": fid,
                    "titulo": a.get_text(" ", strip=True),
                    "titulo_original": _campo(texto, "Título original"),
                    "diretor": _campo(texto, "Direção"),
                    "horas": horas[:8],
                    "dublado": "Dublado" in texto and "Legendado" not in texto,
                })
        except Exception as e:
            avisos.append(f"{nome}: {e}")
    return filmes, avisos


# ---------- 2. Planilha: sessões de repertório ----------

def sessoes_planilha():
    url, chave = os.environ.get("FEEDBACK_URL"), os.environ.get("FEEDBACK_KEY")
    if not url or not chave:
        return []
    try:
        r = requests.get(url, params={"a": "sessoes", "k": chave}, timeout=30)
        r.raise_for_status()
        return r.json().get("sessoes", [])
    except Exception as e:
        print(f"[aviso] não consegui ler as sessões da planilha: {e}", file=sys.stderr)
        return []


# ---------- casamento com o TMDB ----------

def casar_tmdb(get, cache, titulo, original="", ano="", diretor=""):
    """Encontra o id do TMDB. Usa cache para não repetir buscas."""
    chave = _norm(f"{original or titulo}|{ano}|{diretor}")
    mapa = cache.setdefault("casamentos", {})
    if chave in mapa:
        return mapa[chave]
    candidatos = []
    for consulta in [original, titulo]:
        if not consulta:
            continue
        params = {"query": consulta, "language": "pt-BR", "include_adult": "false"}
        if ano and str(ano).isdigit():
            params["year"] = int(ano)
        res = (get("/search/movie", **params) or {}).get("results", [])
        if not res and "year" in params:
            params.pop("year")
            res = (get("/search/movie", **params) or {}).get("results", [])
        candidatos += res[:5]
        if candidatos:
            break
    escolhido = None
    dir_norm = _norm(diretor)
    for c in candidatos[:5]:
        if not dir_norm:
            escolhido = c["id"]
            break
        cred = get(f"/movie/{c['id']}/credits") or {}
        nomes = [_norm(p["name"]) for p in cred.get("crew", []) if p.get("job") == "Director"]
        sobrenome = dir_norm.split()[-1] if dir_norm else ""
        if any(sobrenome and sobrenome in n for n in nomes):
            escolhido = c["id"]
            break
    if escolhido is None and candidatos and not dir_norm:
        escolhido = candidatos[0]["id"]
    mapa[chave] = escolhido
    return escolhido


# ---------- horários que servem para vocês ----------

def horario_ok(data_iso, hora, cfg):
    """Noites de dia útil e fins de semana. Tarde de dia útil = 'especial'."""
    h = cfg.get("horarios", {})
    try:
        d = dt.date.fromisoformat(data_iso)
        hh, mm = map(int, hora.split(":"))
    except (ValueError, AttributeError):
        return "ok"  # sem hora conhecida: não descarta
    if d.weekday() >= 5:
        return "ok"
    return "ok" if hh * 60 + mm >= h.get("dia_util_a_partir", 19) * 60 else "especial"


# ---------- distância de casa ----------

def distancia_km(sessao, cfg):
    """Distância em linha reta da casa até a sala (km). Sem coordenada: 99."""
    import math
    casa = cfg.get("casa", {})
    lat, lng = sessao.get("lat"), sessao.get("lng")
    if lat is None or lng is None:
        nome = sessao.get("sala", "").lower()
        for trecho, (a, b) in (cfg.get("salas_coordenadas") or {}).items():
            if trecho.lower() in nome:
                lat, lng = a, b
                break
    if lat is None or lng is None or "lat" not in casa:
        return 99.0
    r = 6371
    p1, p2 = math.radians(casa["lat"]), math.radians(lat)
    dp, dl = p2 - p1, math.radians(lng - casa["lng"])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(h)), 1)
