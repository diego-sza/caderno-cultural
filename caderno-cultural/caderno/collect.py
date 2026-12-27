"""Coleta diária do Caderno Cultural (fase 1: filmes via TMDB).

Sem IA. Lê config.yaml, consulta o TMDB, aplica as suas avaliações
(vindas da planilha) e grava data/caderno.json, que o e-mail usa.

Variáveis de ambiente:
  TMDB_TOKEN    token "API Read Access Token" do TMDB (obrigatório)
  FEEDBACK_URL  endereço do app da planilha (opcional)
  FEEDBACK_KEY  chave secreta do app da planilha (opcional)
"""
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

import requests
import yaml

RAIZ = Path(__file__).resolve().parent.parent
DADOS = RAIZ / "data"
CACHE_ARQ = DADOS / "cache.json"
SAIDA_ARQ = DADOS / "caderno.json"
API = "https://api.themoviedb.org/3"
IMG = "https://image.tmdb.org/t/p/w185"
CACHE_PESSOA_DIAS = 30

_sessao = requests.Session()


def get(caminho, **params):
    """GET no TMDB com novas tentativas. Substituível nos testes."""
    url = f"{API}{caminho}"
    for tentativa in range(4):
        r = _sessao.get(url, params=params, timeout=20)
        if r.status_code == 429:
            time.sleep(2 + tentativa * 2)
            continue
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()
    r.raise_for_status()


# ---------- utilidades ----------

def hoje():
    return dt.date.today()


def data(s):
    try:
        return dt.date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def carregar_json(caminho, padrao):
    try:
        return json.loads(caminho.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return padrao


# ---------- avaliações da planilha ----------

def ler_avaliacoes():
    url, chave = os.environ.get("FEEDBACK_URL"), os.environ.get("FEEDBACK_KEY")
    vazio = {"avaliacoes": [], "pessoas": []}
    if not url or not chave:
        return vazio
    try:
        r = requests.get(url, params={"a": "export", "k": chave}, timeout=30)
        r.raise_for_status()
        dados = r.json()
        return {"avaliacoes": dados.get("avaliacoes", []), "pessoas": dados.get("pessoas", [])}
    except Exception as e:  # a coleta não para por causa disso
        print(f"[aviso] não consegui ler as avaliações: {e}", file=sys.stderr)
        return vazio


def montar_perfil(fb, cfg):
    """Transforma as avaliações em pesos por característica."""
    pesos_resp = cfg["respostas"]
    afinidade, ja_avaliados = {}, set()
    seguidos, silenciados = set(), set()
    for p in fb["pessoas"]:
        pid = str(p.get("id"))
        if p.get("acao") == "seguir":
            seguidos.add(pid)
            silenciados.discard(pid)
        elif p.get("acao") == "silenciar":
            silenciados.add(pid)
            seguidos.discard(pid)
    for a in fb["avaliacoes"]:
        ja_avaliados.add(str(a.get("item")))
        peso = pesos_resp.get(a.get("resposta"), 0)
        if a.get("resposta") == "excelente":
            for pid in a.get("diretores", []):
                if str(pid) not in silenciados:
                    seguidos.add(str(pid))
        for f in a.get("tracos", []):
            afinidade[f] = afinidade.get(f, 0) + peso
    return {"afinidade": afinidade, "avaliados": ja_avaliados,
            "seguidos": seguidos, "silenciados": silenciados}


# ---------- diretores ----------

def reputacao_diretor(pid, cache, cfg):
    """Quantos filmes bem avaliados a pessoa dirigiu (com cache de 30 dias)."""
    pessoas = cache.setdefault("pessoas", {})
    c = pessoas.get(str(pid))
    if c and (hoje() - data(c["em"])).days < CACHE_PESSOA_DIAS:
        return c
    cred = get(f"/person/{pid}/movie_credits", language="pt-BR") or {}
    regra = cfg["autor"]
    dirigidos = [m for m in cred.get("crew", []) if m.get("job") == "Director"]
    bons = [m for m in dirigidos
            if (m.get("vote_count") or 0) >= regra["votos_minimos"]
            and (m.get("vote_average") or 0) >= regra["nota_minima"]]
    recentes = [{"id": m["id"], "data": m.get("release_date") or ""} for m in dirigidos]
    c = {"em": hoje().isoformat(), "bons": len(bons), "filmes": recentes}
    pessoas[str(pid)] = c
    return c


# ---------- candidatos ----------

def descobrir_estreias_br(cfg):
    j = cfg["janelas"]
    ini = hoje() - dt.timedelta(days=j["recentes_dias"])
    fim = hoje() + dt.timedelta(days=j["radar_dias"])
    ids = []
    for pagina in range(1, 11):
        res = get("/discover/movie", region="BR", with_release_type="2|3",
                  **{"release_date.gte": ini.isoformat(), "release_date.lte": fim.isoformat()},
                  sort_by="popularity.desc", include_adult="false", page=pagina,
                  language="pt-BR")
        if not res:
            break
        ids += [m["id"] for m in res.get("results", [])]
        if pagina >= res.get("total_pages", 1):
            break
    return ids


def filmes_de_autores(cache, perfil, cfg):
    """Filmes recentes ou futuros de autores conhecidos, mesmo sem data no Brasil."""
    limite = hoje() - dt.timedelta(days=30 * cfg["janelas"]["radar_sem_data_meses"])
    regra = cfg["autor"]
    ids = set()
    for pid, c in cache.get("pessoas", {}).items():
        autor = c["bons"] >= regra["filmes_minimos"] or pid in perfil["seguidos"]
        if not autor or pid in perfil["silenciados"]:
            continue
        for f in c["filmes"]:
            d = data(f["data"])
            if d is None or d >= limite:
                ids.add(f["id"])
    return ids


def semear_autores(cache, cfg):
    """Na primeira coleta, aprende quem são os autores a partir de filmes
    aclamados (sem depender do seu gosto). Roda só enquanto o cache é pequeno."""
    if len(cache.get("pessoas", {})) >= 80:
        return
    print("Semeando autores a partir de filmes aclamados…")
    for pagina in range(1, 11):
        res = get("/discover/movie", sort_by="vote_average.desc",
                  **{"vote_count.gte": 800, "primary_release_date.gte": "1995-01-01"},
                  include_adult="false", page=pagina) or {}
        for m in res.get("results", []):
            cred = get(f"/movie/{m['id']}/credits") or {}
            for c in cred.get("crew", []):
                if c.get("job") == "Director":
                    reputacao_diretor(c["id"], cache, cfg)


def data_brasil(det):
    for pais in det.get("release_dates", {}).get("results", []):
        if pais.get("iso_3166_1") == "BR":
            datas = [data(r.get("release_date")) for r in pais.get("release_dates", [])
                     if r.get("type") in (2, 3)]
            datas = [d for d in datas if d]
            return min(datas) if datas else None
    return None


# ---------- pontuação ----------

def pontuar(det, cache, perfil, cfg):
    p = cfg["pesos"]
    motivos, pontos = [], 0.0
    diretores = [c for c in det.get("credits", {}).get("crew", []) if c.get("job") == "Director"]

    melhor = 0
    for d in diretores:
        pid = str(d["id"])
        if pid in perfil["silenciados"]:
            return None, ["diretor silenciado"]
        rep = reputacao_diretor(d["id"], cache, cfg)
        melhor = max(melhor, rep["bons"])
        if pid in perfil["seguidos"]:
            pontos += p["autor_seguido"]
            motivos.append(f"você segue {d['name']}")
    if melhor >= cfg["autor"]["filmes_minimos"]:
        pontos += min(melhor * p["autor_por_filme"], p["autor_teto"])
        motivos.append(f"diretor com {melhor} filmes bem avaliados")

    empresas = [e["name"] for e in det.get("production_companies", [])]
    arte = [e for e in empresas if any(a.lower() in e.lower() for a in cfg["produtoras_arte"])]
    if arte:
        pontos += p["produtora_arte"]
        motivos.append(f"produção {arte[0]}")

    if det.get("belongs_to_collection"):
        pontos += p["franquia"]
    else:
        pontos += p["nao_franquia"]

    votos, nota = det.get("vote_count") or 0, det.get("vote_average") or 0
    if votos >= 40 and nota > 6.5:
        pontos += (nota - 6.5) * p["nota_propria"]
        motivos.append(f"nota {nota:.1f} no TMDB")

    if det.get("original_language") not in (None, "en"):
        pontos += p["idioma_nao_ingles"]

    palavras = [k["name"].lower() for k in det.get("keywords", {}).get("keywords", [])]
    if any(k in palavras for k in cfg["palavras_chave_arte"]):
        pontos += p["palavra_chave_arte"]
        motivos.append("marcado como cinema de arte")

    generos = [g["id"] for g in det.get("genres", [])]
    if 99 in generos:
        pontos += p["documentario"]

    tracos = tracos_do_filme(det)
    afin = sum(perfil["afinidade"].get(t, 0) for t in tracos)
    afin = max(-p["afinidade_teto"], min(p["afinidade_teto"], afin))
    if afin >= 1:
        motivos.append("parecido com o que você marcou")
    elif afin <= -1:
        motivos.append("parecido com o que você descartou")
    return {"base": round(pontos, 2), "afinidade": round(afin, 2),
            "total": round(pontos + afin, 2)}, motivos


def tracos_do_filme(det):
    t = [f"genero:{g['id']}" for g in det.get("genres", [])]
    t += [f"pais:{c['iso_3166_1']}" for c in det.get("production_countries", [])]
    t += [f"diretor:{c['id']}" for c in det.get("credits", {}).get("crew", []) if c.get("job") == "Director"]
    if det.get("original_language"):
        t.append(f"idioma:{det['original_language']}")
    dur = det.get("runtime") or 0
    if dur >= 150:
        t.append("duracao:longa")
    elif 0 < dur <= 80:
        t.append("duracao:curta")
    return t


# ---------- montagem ----------

def item(det, pts, motivos, d_br, descoberta):
    diretores = [{"id": c["id"], "nome": c["name"]}
                 for c in det.get("credits", {}).get("crew", []) if c.get("job") == "Director"]
    sinopse = (det.get("overview") or "").strip()
    if len(sinopse) > 240:
        sinopse = sinopse[:237].rsplit(" ", 1)[0] + "…"
    return {
        "id": f"tmdb:{det['id']}",
        "tipo": "filme",
        "titulo": det.get("title"),
        "titulo_original": det.get("original_title"),
        "ano": (det.get("release_date") or "")[:4],
        "diretores": diretores,
        "paises": [c["iso_3166_1"] for c in det.get("production_countries", [])],
        "duracao": det.get("runtime"),
        "data_br": d_br.isoformat() if d_br else None,
        "sinopse": sinopse,
        "poster": f"{IMG}{det['poster_path']}" if det.get("poster_path") else None,
        "link": f"https://www.themoviedb.org/movie/{det['id']}",
        "pontos": pts,
        "motivos": motivos[:3],
        "tracos": tracos_do_filme(det),
        "descoberta": descoberta,
    }


def escolher(candidatos, limite, fracao, corte):
    """Separa vagas do perfil e vagas de descoberta."""
    bons = [c for c in candidatos if c["pontos"]["total"] >= corte]
    n_desc = int(round(limite * fracao))
    perfil = sorted(bons, key=lambda c: -c["pontos"]["total"])
    escolhidos = perfil[: limite - n_desc]
    resto = [c for c in bons if c not in escolhidos and c["pontos"]["afinidade"] <= 0]
    resto.sort(key=lambda c: -c["pontos"]["base"])
    for c in resto[:n_desc]:
        c["descoberta"] = True
        escolhidos.append(c)
    faltam = limite - len(escolhidos)
    if faltam > 0:
        escolhidos += [c for c in perfil if c not in escolhidos][:faltam]
    return escolhidos


def main():
    if not os.environ.get("TMDB_TOKEN"):
        sys.exit("Falta o segredo TMDB_TOKEN.")
    _sessao.headers["Authorization"] = f"Bearer {os.environ['TMDB_TOKEN']}"
    cfg = yaml.safe_load((RAIZ / "config.yaml").read_text(encoding="utf-8"))
    DADOS.mkdir(exist_ok=True)
    cache = carregar_json(CACHE_ARQ, {})
    perfil = montar_perfil(ler_avaliacoes(), cfg)
    semear_autores(cache, cfg)

    ids = set(descobrir_estreias_br(cfg)) | filmes_de_autores(cache, perfil, cfg)
    j = cfg["janelas"]
    lim_quinzena = hoje() + dt.timedelta(days=j["quinzena_dias"])
    lim_recentes = hoje() - dt.timedelta(days=j["recentes_dias"])
    lim_radar = hoje() + dt.timedelta(days=j["radar_dias"])
    lim_sem_data = hoje() - dt.timedelta(days=30 * j["radar_sem_data_meses"])

    quinzena, radar, erros = [], [], []
    for fid in sorted(ids):
        if f"tmdb:{fid}" in perfil["avaliados"]:
            continue
        try:
            det = get(f"/movie/{fid}", language="pt-BR",
                      append_to_response="credits,release_dates,keywords")
            if not det:
                continue
            pts, motivos = pontuar(det, cache, perfil, cfg)
            if pts is None:
                continue
            d_br = data_brasil(det)
            lancamento = data(det.get("release_date"))
            if d_br and lim_recentes <= d_br <= lim_quinzena:
                quinzena.append(item(det, pts, motivos, d_br, False))
            elif d_br and lim_quinzena < d_br <= lim_radar:
                radar.append(item(det, pts, motivos, d_br, False))
            elif not d_br and lancamento and lancamento >= lim_sem_data:
                motivos.append("ainda sem data no Brasil")
                radar.append(item(det, pts, motivos, None, False))
        except Exception as e:
            erros.append(f"filme {fid}: {e}")

    lim = cfg["limites"]
    saida = {
        "gerado_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
        "secoes": {
            "ultima_chance": [],  # fase 2: sessões e exposições com prazo
            "quinzena": sorted(escolher(quinzena, lim["quinzena"], lim["descoberta_fracao"], lim["corte_minimo"]),
                               key=lambda c: c["data_br"] or "9999"),
            "radar": escolher(radar, lim["radar"], lim["descoberta_fracao"], lim["corte_minimo"]),
        },
        "estatisticas": {"candidatos": len(ids), "quinzena_avaliados": len(quinzena),
                         "radar_avaliados": len(radar), "erros": len(erros)},
        "erros": erros[:20],
    }
    SAIDA_ARQ.write_text(json.dumps(saida, ensure_ascii=False, indent=1), encoding="utf-8")
    CACHE_ARQ.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(saida["estatisticas"], ensure_ascii=False))
    if len(erros) > max(5, len(ids) // 3):
        sys.exit("Muitos erros na coleta; veja data/caderno.json.")


if __name__ == "__main__":
    main()
