"""Sessões de cinema em São Paulo pelo Ingresso.com.

Usa a mesma API pública (não oficial) que o site do Ingresso.com usa para
montar as páginas. Uma consulta por sala por dia, com cache do resto.
Traz até ~10 dias de sessões, com sala, horário, legendado/dublado,
distribuidora e diretor.
"""
import datetime as dt
import sys

import requests

API = "https://api-content.ingresso.com"
CIDADE = 1  # São Paulo
UA = {"User-Agent": "Mozilla/5.0 (caderno-cultural; uso pessoal)", "Accept": "application/json"}


def _get(caminho, **params):
    r = requests.get(API + caminho, params=params, headers=UA, timeout=30)
    r.raise_for_status()
    return r.json()


def _evento(cache, url_key):
    """Detalhes do filme (diretor, país, distribuidora), com cache de 30 dias."""
    c = cache.setdefault("ingresso_eventos", {})
    e = c.get(url_key)
    if e and (dt.date.today() - dt.date.fromisoformat(e["em"])).days < 30:
        return e
    d = _get(f"/v0/events/url-key/{url_key}/partnership/home")
    e = {"em": dt.date.today().isoformat(), "diretor": d.get("director") or "",
         "titulo_original": d.get("originalTitle") or "",
         "pais": d.get("countryOrigin") or "", "distribuidora": d.get("distributor") or "",
         "estreia": ((d.get("premiereDate") or {}).get("localDate") or "")[:10]}
    c[url_key] = e
    return e


def coletar(cache):
    """Retorna {url_key: {titulo, titulo_original, ano, diretor, distribuidora,
    estreia, sessoes: [{data, hora, sala, obs, dublado}]}} e uma lista de avisos."""
    filmes, avisos = {}, []
    try:
        salas = _get(f"/v0/theaters/city/{CIDADE}/partnership/home")
        salas = salas.get("items", salas) if isinstance(salas, dict) else salas
    except Exception as e:
        return {}, [f"Ingresso.com: lista de salas falhou ({e})"]
    for sala in salas:
        try:
            dias = _get(f"/v0/sessions/city/{CIDADE}/theater/{sala['id']}/partnership/home")
        except Exception as e:
            avisos.append(f"Ingresso.com, {sala.get('name')}: {e}")
            continue
        for dia in dias or []:
            for m in dia.get("movies", []):
                f = filmes.setdefault(m["urlKey"], {
                    "titulo": m.get("title"), "titulo_original": m.get("originalTitle") or "",
                    "ano": m.get("releaseYear") or "", "distribuidora": m.get("distributor") or "",
                    "link": f"https://www.ingresso.com/filme/{m['urlKey']}?city=sao-paulo",
                    "reexibicao": bool(m.get("isReexhibition")), "sessoes": []})
                for sala_sessao in (m.get("rooms") or []):
                    for s in sala_sessao.get("sessions", []):
                        data_local = ((s.get("realDate") or s.get("date") or {}).get("localDate") or "")[:10]
                        tipos = s.get("type") or []
                        f["sessoes"].append({
                            "data": data_local or dia.get("date"), "hora": s.get("time", ""),
                            "sala": sala.get("name", ""),
                            "lat": (sala.get("geolocation") or {}).get("lat"),
                            "lng": (sala.get("geolocation") or {}).get("lng"),
                            "obs": "dublado" if "Dublado" in tipos else "",
                            "dublado": "Dublado" in tipos, "fonte": "ingresso"})
    for url_key, f in filmes.items():
        try:
            f.update({k: v for k, v in _evento(cache, url_key).items() if k != "em" and v})
        except Exception as e:
            avisos.append(f"Ingresso.com, detalhes de {f['titulo']}: {e}")
    return filmes, avisos


def em_breve(cache):
    """Estreias anunciadas em São Paulo, com data e distribuidora."""
    try:
        r = _get(f"/v1/carousels/{CIDADE}", partnership="home", carousels="em-breve")
    except Exception as e:
        print(f"[aviso] Ingresso.com em breve: {e}", file=sys.stderr)
        return {}
    filmes = {}
    for bloco in r.get("items", []):
        for m in bloco.get("contentItems", []):
            slug = m.get("slug")
            if not slug:
                continue
            filmes[slug] = {"titulo": m.get("title"), "ano": m.get("releaseYear") or "",
                            "estreia": ((m.get("premiereDate") or {}).get("localDate") or "")[:10],
                            "link": f"https://www.ingresso.com/filme/{slug}?city=sao-paulo"}
    for slug, f in filmes.items():
        try:
            f.update({k: v for k, v in _evento(cache, slug).items() if k != "em" and v})
        except Exception:
            pass
    return filmes
