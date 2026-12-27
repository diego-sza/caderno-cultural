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

import ingresso
import salas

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
    na_lista, respondidos = set(), set()
    for a in fb["avaliacoes"]:
        item_id, resp = str(a.get("item")), a.get("resposta")
        if resp in ("pular", "desfeito"):
            continue  # pulado ou desfeito: pode voltar no jogo e não muda nada
        respondidos.add(item_id)
        # "Quero ver" e "Talvez" mantêm o filme no caderno; o resto o tira
        if resp in ("querover", "talvez", "imperdivel", "curioso"):
            na_lista.add(item_id)
            ja_avaliados.discard(item_id)
        else:
            ja_avaliados.add(item_id)
            na_lista.discard(item_id)
        peso = pesos_resp.get(resp, 0)
        if a.get("resposta") == "excelente":
            for pid in a.get("diretores", []):
                if str(pid) not in silenciados:
                    seguidos.add(str(pid))
        for f in a.get("tracos", []):
            afinidade[f] = afinidade.get(f, 0) + peso
    return {"afinidade": afinidade, "avaliados": ja_avaliados, "na_lista": na_lista,
            "respondidos": respondidos, "seguidos": seguidos, "silenciados": silenciados}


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


def so_streaming(det):
    """True se o filme já tem lançamentos registrados e nenhum é em cinema
    (estreia em festival, limitado ou circuito). Ex.: filmes só da Netflix."""
    tipos = [r.get("type") for pais in det.get("release_dates", {}).get("results", [])
             for r in pais.get("release_dates", [])]
    return bool(tipos) and not any(t in (1, 2, 3) for t in tipos)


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
    if votos >= p.get("nota_votos_minimos", 150) and nota > 6.5:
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
    animacao = 16 in generos
    if 10751 in generos and not animacao:
        pontos += p.get("familia", 0)
    if animacao:
        a = cfg.get("animacao", {})
        sinais = []
        estudio = [e for e in empresas if any(x.lower() in e.lower() for x in a.get("estudios", []))]
        if estudio:
            pontos += a.get("estudio", 0)
            sinais.append(f"animação de {estudio[0]}")
        tecnica = [k for k in palavras if k in [t.lower() for t in a.get("tecnicas", [])]]
        if tecnica:
            pontos += a.get("tecnica", 0)
            sinais.append(f"técnica: {tecnica[0]}")
        if melhor >= cfg["autor"]["filmes_minimos"]:
            sinais.append("diretor de animação reconhecido")
        if votos >= p.get("nota_votos_minimos", 150) and nota >= a.get("nota_alta", 7.2):
            sinais.append("animação bem avaliada")
        if sinais:
            pontos += a.get("bonus_com_qualidade", 0)
            motivos.insert(0, sinais[0])
        else:
            pontos += a.get("sem_sinal", 0)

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

ESTUDIOS_ANIMACAO = []  # preenchido em main() a partir do config.yaml
ELENCO = {"popularidade_minima": 8.0, "maximo": 3}


def estudio_animacao(det):
    """Para animação: o estúdio de autor reconhecido, ou a primeira produtora."""
    if not any(g["id"] == 16 for g in det.get("genres", [])):
        return None
    empresas = [e["name"] for e in det.get("production_companies", [])]
    for e in empresas:
        if any(x.lower() in e.lower() for x in ESTUDIOS_ANIMACAO):
            return e
    return empresas[0] if empresas else None


def item(det, pts, motivos, d_br, descoberta, onde=None, sessoes=None):
    crew = det.get("credits", {}).get("crew", [])
    diretores = [{"id": c["id"], "nome": c["name"]} for c in crew if c.get("job") == "Director"]
    roteiro, vistos = [], set()
    for c in crew:
        if c.get("job") in ("Screenplay", "Writer") and c["id"] not in vistos:
            vistos.add(c["id"])
            roteiro.append({"id": c["id"], "nome": c["name"]})
    return {
        "id": f"tmdb:{det['id']}",
        "tipo": "filme",
        "titulo": det.get("title"),
        "titulo_original": det.get("original_title"),
        "ano": (det.get("release_date") or "")[:4],
        "diretores": diretores,
        "roteiro": roteiro[:3],
        "producao": [e["name"] for e in det.get("production_companies", [])][:2],
        # só informativo, não entra na pontuação
        "elenco": [{"id": c["id"], "nome": c["name"]}
                   for c in det.get("credits", {}).get("cast", [])[:10]
                   if (c.get("popularity") or 0) >= ELENCO["popularidade_minima"]][:ELENCO["maximo"]],
        "paises": [c["iso_3166_1"] for c in det.get("production_countries", [])],
        "duracao": det.get("runtime"),
        "data_br": d_br.isoformat() if d_br else None,
        "onde": onde or [],
        "sessoes": sessoes or [],
        "poster": f"{IMG}{det['poster_path']}" if det.get("poster_path") else None,
        "link": f"https://www.themoviedb.org/movie/{det['id']}",
        "pontos": pts,
        "motivos": motivos[:3],
        "tracos": tracos_do_filme(det),
        "descoberta": descoberta,
        "animacao": any(g["id"] == 16 for g in det.get("genres", [])),
        "estudio": estudio_animacao(det),
    }


def escolher_sessoes(lista, det, cfg, maximo=6):
    """Até 6 sessões: sem dublagem quando houver legendada; salas favoritas e
    de arte primeiro. Mostradas por data e, no mesmo dia, da mais perto de
    casa para a mais longe."""
    if not lista:
        return []
    vistos, unicas = set(), []
    for x in lista:
        k = (x["data"], x["hora"], x["sala"])
        if k not in vistos:
            vistos.add(k)
            unicas.append(dict(x, km=salas.distancia_km(x, cfg)))
    # no circuito comercial, tarde de dia útil não interessa; no repertório pode ser especial
    unicas = [x for x in unicas if not (x.get("fonte") == "ingresso" and x["horario"] != "ok")]
    if det.get("original_language") != "pt" and any(not x.get("dublado") for x in unicas):
        unicas = [x for x in unicas if not x.get("dublado")]
    favoritas = [n.lower() for n in cfg.get("salas", {}).get("favoritas", []) or []]
    arte = [n.lower() for n in cfg.get("salas", {}).get("arte", [])]
    def rank(x):
        nome = x["sala"].lower()
        return next((i for i, n in enumerate(favoritas) if n in nome), 99)
    for x in unicas:
        x["favorita"] = rank(x) < 99
    def prioridade(x):
        e_arte = any(n in x["sala"].lower() for n in arte) or x.get("fonte") != "ingresso"
        return (rank(x), not e_arte, x["horario"] != "ok", x["data"], x["km"], x["hora"])
    melhores = sorted(unicas, key=prioridade)[:maximo]
    return sorted(melhores, key=lambda x: (x["data"], rank(x), x["km"], x["hora"]))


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


# ---------- jogo de avaliação ----------

HIST_ARQ = DADOS / "historico.json"


def atualizar_historico(saida, dias=60):
    """Guarda os filmes que já apareceram no caderno, para voltarem no jogo."""
    hist = carregar_json(HIST_ARQ, {})
    hoje_iso = hoje().isoformat()
    for secao in saida["secoes"].values():
        for it in secao:
            h = hist.setdefault(it["id"], {"desde": hoje_iso})
            h.update({k: it.get(k) for k in ("titulo", "titulo_original", "ano", "diretores", "poster", "tracos", "paises")})
            h["ultimo"] = hoje_iso
    limite = (hoje() - dt.timedelta(days=dias)).isoformat()
    hist = {k: v for k, v in hist.items() if v.get("ultimo", "") >= limite}
    HIST_ARQ.write_text(json.dumps(hist, ensure_ascii=False), encoding="utf-8")
    return hist


def _pool_jogo(cache, cfg):
    """Filmes conhecidos e variados para perguntar (renovado a cada 30 dias)."""
    c = cache.get("jogo_pool")
    if c and (hoje() - data(c["em"])).days < 30 and c["filmes"]:
        return c["filmes"]
    filmes = {}
    def juntar(res):
        for m in (res or {}).get("results", []):
            if m.get("id") and m.get("poster_path"):
                filmes[m["id"]] = {"ano": (m.get("release_date") or "")[:4], "idioma": m.get("original_language"),
                                   "generos": m.get("genre_ids", []), "votos": m.get("vote_count", 0)}
    for pagina in range(1, 9):  # aclamados e muito vistos
        juntar(get("/discover/movie", sort_by="vote_average.desc", **{"vote_count.gte": 2000},
                   include_adult="false", page=pagina))
    for idioma in cfg.get("jogo", {}).get("idiomas", []):  # cinema de vários países
        for pagina in (1, 2):
            juntar(get("/discover/movie", sort_by="vote_average.desc", with_original_language=idioma,
                       **{"vote_count.gte": 300}, include_adult="false", page=pagina))
    juntar(get("/discover/movie", sort_by="vote_average.desc", with_genres="16",  # animação
               **{"vote_count.gte": 500}, include_adult="false", page=1))
    cache["jogo_pool"] = {"em": hoje().isoformat(), "filmes": {str(k): v for k, v in filmes.items()}}
    return cache["jogo_pool"]["filmes"]


def montar_jogo(cache, perfil, cfg, historico):
    """Fila longa para o jogo sem fim: primeiro os filmes que você marcou "Quero ver"
    no caderno, depois clássicos em ordem de quanto ensinam ao sistema (variedade de
    época, país e gênero, em filmes que você provavelmente já viu). A página tira na
    hora o que já foi respondido, então a fila pode ser maior do que uma sessão."""
    cj = cfg.get("jogo", {})
    fila = cj.get("fila", 150)
    respondidos = perfil["respondidos"]
    detalhes = cache.setdefault("jogo_detalhes", {})

    itens = []
    # do caderno, só voltam os filmes em que você clicou "Quero ver" (e ainda não disse que viu)
    sugeridos = sorted((v | {"id": k} for k, v in historico.items() if k in perfil["na_lista"]),
                       key=lambda v: v.get("ultimo", ""), reverse=True)
    for h in sugeridos:
        itens.append({"id": h["id"], "titulo": h.get("titulo"), "titulo_original": h.get("titulo_original"),
                      "ano": h.get("ano"), "diretores": h.get("diretores") or [], "paises": h.get("paises") or [],
                      "poster": h.get("poster"), "tracos": h.get("tracos") or [],
                      "origem": "querover", "desde": h.get("desde")})

    ja = {i["id"] for i in itens}
    candidatos = []
    for fid, m in _pool_jogo(cache, cfg).items():
        chave = f"tmdb:{fid}"
        if chave in respondidos or chave in ja:
            continue
        tr = {f"genero:{g}" for g in m["generos"]} | {f"idioma:{m['idioma']}"}
        if m["ano"][:3]:
            tr.add(f"decada:{m['ano'][:3]}0")
        candidatos.append((fid, m, tr))
    # ordem gulosa: cada filme deve trazer traços que o sistema ainda não conhece
    cobertos = set(perfil["afinidade"])
    escolhidos = []
    while candidatos and len(escolhidos) < fila:
        melhor = max(candidatos, key=lambda c: len(c[2] - cobertos) * 2 + min(c[1]["votos"], 20000) / 10000)
        candidatos.remove(melhor)
        escolhidos.append(melhor)
        cobertos |= melhor[2]
    for fid, m, tr in escolhidos:
        det = detalhes.get(str(fid))
        if not det:  # detalhes ficam no cache: só filmes novos na fila custam chamadas ao TMDB
            d = get(f"/movie/{fid}", language="pt-BR", append_to_response="credits")
            if not d:
                continue
            det = detalhes[str(fid)] = {
                "titulo": d.get("title"), "titulo_original": d.get("original_title"),
                "ano": (d.get("release_date") or "")[:4],
                "diretores": [{"id": c["id"], "nome": c["name"]} for c in d.get("credits", {}).get("crew", [])
                              if c.get("job") == "Director"],
                "paises": [c["iso_3166_1"] for c in d.get("production_countries", [])],
                "poster": f"https://image.tmdb.org/t/p/w342{d['poster_path']}" if d.get("poster_path") else None,
                "tracos": tracos_do_filme(d)}
        itens.append({"id": f"tmdb:{fid}", **det, "origem": "classico"})
    return {"gerado_em": hoje().isoformat(), "itens": itens}


def main():
    if not os.environ.get("TMDB_TOKEN"):
        sys.exit("Falta o segredo TMDB_TOKEN.")
    _sessao.headers["Authorization"] = f"Bearer {os.environ['TMDB_TOKEN']}"
    cfg = yaml.safe_load((RAIZ / "config.yaml").read_text(encoding="utf-8"))
    ESTUDIOS_ANIMACAO[:] = cfg.get("animacao", {}).get("estudios", [])
    ELENCO.update(cfg.get("elenco", {}))
    DADOS.mkdir(exist_ok=True)
    cache = carregar_json(CACHE_ARQ, {})
    perfil = montar_perfil(ler_avaliacoes(), cfg)
    semear_autores(cache, cfg)

    ids = set(descobrir_estreias_br(cfg)) | filmes_de_autores(cache, perfil, cfg)

    # Onde passa: em cartaz (AdoroCinema) e sessões de repertório (planilha)
    amostras = DADOS / "amostras"
    amostras.mkdir(exist_ok=True)
    onde, sessoes, avisos = {}, {}, []
    cartaz, av = salas.em_cartaz(cfg, cache, amostras)
    avisos += av
    for f in cartaz:
        tid = cache.setdefault("adoro", {}).get(f["adoro_id"])
        if tid is None:
            tid = salas.casar_tmdb(get, cache, f["titulo"], f["titulo_original"], "", f["diretor"])
            cache["adoro"][f["adoro_id"]] = tid
        if tid:
            onde.setdefault(tid, []).append({"sala": f["sala"], "horas": f["horas"], "dublado": f["dublado"]})
    sem_casar = []
    for r in salas.sessoes_planilha():
        d = data(str(r.get("data", "")))
        if not d or not (hoje() <= d <= hoje() + dt.timedelta(days=21)):
            continue
        tid = salas.casar_tmdb(get, cache, r.get("titulo", ""), r.get("titulo_original", ""),
                               str(r.get("ano", "")), r.get("diretor", ""))
        if not tid:
            sem_casar.append(r.get("titulo", ""))
            continue
        sessoes.setdefault(tid, []).append({
            "data": d.isoformat(), "hora": str(r.get("hora", ""))[:5], "sala": r.get("sala", ""),
            "obs": r.get("obs", ""), "fonte": r.get("fonte", "") or "planilha", "dublado": False,
            "horario": salas.horario_ok(d.isoformat(), str(r.get("hora", "")), cfg)})
    # Ingresso.com: sessões dos próximos ~10 dias e estreias anunciadas
    extra = {}
    ing, av = ingresso.coletar(cache)
    avisos += av
    breve = ingresso.em_breve(cache)
    mapa_ing = cache.setdefault("ingresso_tmdb", {})
    for chave, f in list(ing.items()) + list(breve.items()):
        if chave not in mapa_ing:
            mapa_ing[chave] = salas.casar_tmdb(get, cache, f.get("titulo", ""), f.get("titulo_original", ""),
                                               str(f.get("ano", "")), (f.get("diretor") or "").split(",")[0])
        tid = mapa_ing[chave]
        if not tid:
            continue
        e = extra.setdefault(tid, {})
        for k in ("distribuidora", "estreia", "link", "reexibicao"):
            if f.get(k) and not e.get(k):
                e[k] = f[k]
        for x in f.get("sessoes", []):
            d = data(x["data"])
            if d and hoje() <= d <= hoje() + dt.timedelta(days=21):
                sessoes.setdefault(tid, []).append(dict(x, horario=salas.horario_ok(x["data"], x["hora"], cfg)))
    ids |= set(onde) | set(sessoes) | set(extra)
    j = cfg["janelas"]
    lim_quinzena = hoje() + dt.timedelta(days=j["quinzena_dias"])
    lim_recentes = hoje() - dt.timedelta(days=j["recentes_dias"])
    lim_radar = hoje() + dt.timedelta(days=j["radar_dias"])
    lim_sem_data = hoje() - dt.timedelta(days=30 * j["radar_sem_data_meses"])

    quinzena, radar, ultima, erros, avaliados = [], [], [], [], []
    pw = cfg["pesos"]
    for fid in sorted(ids):
        if f"tmdb:{fid}" in perfil["avaliados"]:
            continue
        try:
            det = get(f"/movie/{fid}", language="pt-BR",
                      append_to_response="credits,release_dates,keywords")
            if not det:
                continue
            if so_streaming(det):
                avaliados.append({"titulo": det.get("title"), "total": None, "motivos": ["só streaming/TV"]})
                continue
            pts, motivos = pontuar(det, cache, perfil, cfg)
            if pts is None:
                continue
            avaliados.append({"titulo": det.get("title"), "original": det.get("original_title"),
                              "data_br": (data_brasil(det) or "") and data_brasil(det).isoformat(),
                              "total": pts["total"], "motivos": motivos})
            ex = extra.get(fid, {})
            d_br = data_brasil(det) or data(ex.get("estreia"))
            lancamento = data(det.get("release_date"))
            dist = ex.get("distribuidora", "")
            if dist and any(x.lower() in dist.lower() for x in cfg.get("distribuidoras_arte", [])):
                pts["total"] += pw.get("distribuidora_arte", 0)
            ses = escolher_sessoes(sessoes.get(fid, []), det, cfg)
            salas_ses = {salas._norm(x["sala"]) for x in sessoes.get(fid, [])}
            salas_hoje = [x for x in onde.get(fid, [])
                          if not any(salas._norm(x["sala"]) in n or n in salas._norm(x["sala"]) for n in salas_ses)]
            if ses:
                pts["total"] += pw.get("sessao_repertorio", 0)
                if lancamento and lancamento.year <= cfg["janelas"].get("classico_ate", 2000):
                    pts["total"] += pw.get("classico", 0)
                    motivos.insert(0, "clássico em tela grande")
                # tarde de dia útil só se a sessão for muito especial
                if pts["total"] < cfg["limites"].get("corte_especial", 9):
                    ses = [x for x in ses if x["horario"] == "ok"]
            if salas_hoje:
                arte = [x for x in salas_hoje if any(n.lower() in x["sala"].lower()
                        for n in cfg.get("salas", {}).get("arte", []))]
                if arte:
                    pts["total"] += pw.get("em_cartaz_arte", 0)
            pts["total"] = round(pts["total"], 2)
            avaliados[-1]["total"] = pts["total"]
            antigo = (lancamento and lancamento.year <= hoje().year - cfg["janelas"].get("antigo_anos", 5)) \
                or ex.get("reexibicao")
            if f"tmdb:{fid}" in perfil["na_lista"]:
                motivos.insert(0, "na sua lista")
            novo = lambda: dict(item(det, pts, motivos, d_br, False, salas_hoje, ses),
                                distribuidora=dist, link_ingresso=ex.get("link"),
                                epoca="antigo" if antigo else "lancamento")
            if ses:
                rep = [x for x in ses if x.get("fonte") != "ingresso"]
                ultima_data = data(rep[-1]["data"]) if rep else None
                repertorio = not d_br or d_br < hoje() - dt.timedelta(days=60)
                if rep and repertorio and ultima_data <= hoje() + dt.timedelta(days=cfg["janelas"].get("ultima_chance_dias", 7)):
                    ultima.append(novo())
                else:
                    quinzena.append(novo())
            elif salas_hoje and (not d_br or d_br <= lim_quinzena):
                quinzena.append(novo())
            elif sessoes.get(fid):
                continue  # só havia sessões em horário que não serve
            elif d_br and lim_recentes <= d_br <= lim_quinzena:
                quinzena.append(novo())
            elif d_br and lim_quinzena < d_br <= lim_radar:
                radar.append(novo())
            elif not d_br and lancamento and lancamento >= lim_sem_data:
                motivos.append("ainda sem data no Brasil")
                radar.append(novo())
        except Exception as e:
            erros.append(f"filme {fid}: {e}")

    lim = cfg["limites"]
    saida = {
        "gerado_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
        "secoes": {
            "ultima_chance": sorted(escolher(ultima, lim.get("ultima_chance", 4), 0, lim["corte_minimo"]),
                                    key=lambda c: c["sessoes"][-1]["data"]),
            "quinzena": sorted(escolher(quinzena, lim["quinzena"], lim["descoberta_fracao"], lim["corte_minimo"]),
                               key=lambda c: (c["sessoes"][0]["data"] if c["sessoes"] else c["data_br"] or "0000")),
            "radar": escolher(radar, lim["radar"], lim["descoberta_fracao"], lim["corte_minimo"]),
        },
        "estatisticas": {"candidatos": len(ids), "quinzena_avaliados": len(quinzena),
                         "radar_avaliados": len(radar), "ultima_avaliados": len(ultima),
                         "filmes_em_cartaz": len(cartaz), "salas_com_filmes": len({f["sala"] for f in cartaz}),
                         "ingresso_filmes": len(ing), "ingresso_estreias": len(breve),
                         "sessoes_total": sum(len(v) for v in sessoes.values()),
                         "sessoes_sem_casar": len(sem_casar), "erros": len(erros)},
        "avisos": avisos[:20],
        "sem_casar": sem_casar[:30],
        "erros": erros[:20],
    }
    SAIDA_ARQ.write_text(json.dumps(saida, ensure_ascii=False, indent=1), encoding="utf-8")
    historico = atualizar_historico(saida)
    try:
        jogo = montar_jogo(cache, perfil, cfg, historico)
    except Exception as e:
        jogo = {"itens": [], "erro": str(e)}
    (DADOS / "jogo.json").write_text(json.dumps(jogo, ensure_ascii=False, indent=1), encoding="utf-8")
    avaliados.sort(key=lambda a: -(a["total"] if a["total"] is not None else -99))
    (DADOS / "candidatos.json").write_text(json.dumps(avaliados, ensure_ascii=False, indent=1), encoding="utf-8")
    CACHE_ARQ.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(saida["estatisticas"], ensure_ascii=False))
    if len(erros) > max(5, len(ids) // 3):
        sys.exit("Muitos erros na coleta; veja data/caderno.json.")


if __name__ == "__main__":
    main()
