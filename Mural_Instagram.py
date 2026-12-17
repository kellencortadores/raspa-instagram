"""Mural do Instagram: você cadastra perfis e o programa baixa só as MINIATURAS + o link de cada post.
No mural (página HTML) você marca ♥ (gostei, com a categoria que escrever na hora) ou ✕ (descartar).
O que for descartado nunca mais volta, mesmo quando você atualizar o perfil.
Tudo que você marcou com ♥ fica no arquivo mural_exportacao.json, pronto para outro sistema usar.
Instalar uma vez:  py -m pip install -U instaloader
Se o Instagram pedir login (opcional), faça uma vez no PowerShell:
    py -m instaloader --login SEU_USUARIO
e depois escreva SEU_USUARIO no campo de login do programa.
"""
import html, json, threading, time, unicodedata, urllib.request, webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse
import tkinter as tk
from tkinter import ttk, messagebox

PASTA = Path(__file__).resolve().parent
ARQ_PERFIS = PASTA / "mural_perfis.json"      # lista de perfis (sem categoria)
ARQ_PERFIS_ANTIGO = PASTA / "perfis.json"     # da versão anterior: é aproveitado na 1ª vez
ARQ_POSTS = PASTA / "mural_posts.json"        # perfil -> posts conhecidos (id, data, miniatura...)
ARQ_MARCAS = PASTA / "mural_marcas.json"      # gostei (com categoria) / descartados
ARQ_EXPORT = PASTA / "mural_exportacao.json"  # só os ♥, com categoria, link e miniatura
ARQ_ANTIGO = PASTA / "posts_salvos.json"      # do Busca_Instagram.py: é aproveitado na 1ª vez
ARQ_CONFIG = PASTA / "config_instagram.json"  # login opcional
ARQ_HTML = PASTA / "mural_instagram.html"
PASTA_MINIATURAS = PASTA / "Miniaturas"       # Miniaturas\<perfil>\<codigo>.jpg

TRAVA = threading.Lock()
PORTA = 8767


def carregar(arq, padrao):
    if not arq.exists():
        return padrao
    return json.loads(arq.read_text(encoding="utf-8"))


def salvar(arq, dados):
    arq.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")


def carregar_perfis():
    if ARQ_PERFIS.exists():
        return carregar(ARQ_PERFIS, [])
    antigo = carregar(ARQ_PERFIS_ANTIGO, [])
    if isinstance(antigo, dict):          # versão anterior guardava por categoria: junta tudo
        lista = []
        for usuarios in antigo.values():
            for u in usuarios:
                if u not in lista:
                    lista.append(u)
        return lista
    return antigo


def carregar_posts():
    if ARQ_POSTS.exists():
        return carregar(ARQ_POSTS, {})
    dados = carregar(ARQ_ANTIGO, {})      # aproveita o que o Busca_Instagram.py já baixou
    for d in dados.values():
        for p in d.get("posts", []):
            try:
                dia, mes, ano = p["data"].split("/")
                p["ts"] = ano + mes + dia
            except Exception:
                p["ts"] = ""
    return dados


PERFIS = carregar_perfis()
POSTS = carregar_posts()
MARCAS = carregar(ARQ_MARCAS, {})
MARCAS.setdefault("gostei", {})
MARCAS.setdefault("descartados", {})
for _id, _m in list(MARCAS["gostei"].items()):   # versão anterior guardava só o nome do perfil
    if isinstance(_m, str):
        MARCAS["gostei"][_id] = {"usuario": _m, "categoria": "", "quando": ""}
CONFIG = carregar(ARQ_CONFIG, {"login": ""})


def simples(texto):
    """minúsculas e sem acentos"""
    t = unicodedata.normalize("NFD", texto.lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def usuario_de(texto):
    """aceita 'https://www.instagram.com/fulana/', '@fulana' ou 'fulana'"""
    t = texto.strip().split("?")[0].rstrip("/")
    if "instagram.com/" in t:
        t = t.split("instagram.com/")[1].split("/")[0]
    return t.lstrip("@").strip()


def dica_erro(erro):
    t = str(erro).lower()
    if any(p in t for p in ("login", "401", "403", "429", "wait", "checkpoint", "challenge", "redirect")):
        return ("\n\nO Instagram bloqueou ou pediu login. Espere alguns minutos e tente de novo."
                "\nSe persistir: no PowerShell rode  py -m instaloader --login SEU_USUARIO"
                "\ne escreva SEU_USUARIO no campo de login do programa.")
    return ""


def novo_loader(login):
    import instaloader
    L = instaloader.Instaloader(quiet=True, compress_json=False, download_comments=False,
                                download_geotags=False, save_metadata=False,
                                download_pictures=False, download_videos=False,
                                download_video_thumbnails=False)
    if login:
        try:
            L.load_session_from_file(login)
        except FileNotFoundError:
            raise RuntimeError(f"Sessão de '{login}' não encontrada. No PowerShell rode:\n"
                               f"py -m instaloader --login {login}")
    return L


def baixar_imagem(url, arq):
    pedido = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(pedido, timeout=30) as r:
        arq.write_bytes(r.read())


def ler_perfil(usuario, atual, maximo, antigos, login, progresso):
    """Baixa até `maximo` miniaturas de posts que ainda não conhecemos (e que você não descartou).
    Devolve (dados, erro, atingiu_limite). Se der erro no meio, o que já foi lido é mantido.
    O perfil só é marcado como "completo" quando foi percorrido até o fim; enquanto não estiver
    completo, a busca pula os posts já conhecidos e continua até achar mais `maximo` novos."""
    import instaloader
    L = novo_loader(login)
    perfil = instaloader.Profile.from_username(L.context, usuario)
    existentes = {p["id"]: p for p in (atual or {}).get("posts", [])}
    conhecidos = set(existentes) | set(MARCAS["descartados"])
    completo = (atual or {}).get("completo", False)   # já baixou o perfil até o fim?
    fundo = antigos or not completo        # se não está completo, não usa a parada rápida
    pasta = PASTA_MINIATURAS / usuario
    pasta.mkdir(parents=True, exist_ok=True)
    novos, seguidos, erro, atingiu = [], 0, None, False
    try:
        for post in perfil.get_posts():
            if post.shortcode in conhecidos:
                if not fundo:
                    seguidos += 1       # posts fixados no topo são antigos: só para após 3 seguidos
                    if seguidos >= 3:
                        break
                continue
            seguidos = 0
            if len(novos) >= maximo:
                atingiu = True          # ainda havia posts não baixados
                break
            arq = pasta / f"{post.shortcode}.jpg"
            if not arq.exists():
                try:
                    baixar_imagem(post.url, arq)
                    time.sleep(0.3)
                except Exception:
                    pass
            novos.append({"id": post.shortcode, "legenda": (post.caption or "")[:300],
                          "data": f"{post.date_utc:%d/%m/%Y}", "ts": f"{post.date_utc:%Y%m%d%H%M%S}",
                          "video": bool(post.is_video),
                          "miniatura": f"{usuario}/{post.shortcode}.jpg" if arq.exists() else ""})
            progresso(f"@{usuario}: {len(novos)} de {maximo} miniatura(s)...")
    except Exception as e:
        erro = e
    dados = {"nome": perfil.full_name or usuario, "usuario": usuario,
             "completo": (erro is None and not atingiu),
             "posts": list(existentes.values()) + novos}
    return dados, erro, atingiu


# ---------- exportação (só os ♥) ----------

def exportar():
    indice = {u: {p["id"]: p for p in d.get("posts", [])} for u, d in POSTS.items()}
    itens = []
    for codigo, m in MARCAS["gostei"].items():
        usuario = m.get("usuario", "")
        p = indice.get(usuario, {}).get(codigo)
        if not p:
            continue
        itens.append({
            "categoria": m.get("categoria", ""),
            "perfil": usuario,
            "perfil_nome": POSTS[usuario].get("nome", usuario),
            "id": codigo,
            "link": f"https://www.instagram.com/p/{codigo}/",
            "data": p.get("data", ""),
            "video": p.get("video", False),
            "legenda": p.get("legenda", ""),
            "miniatura": f"Miniaturas/{p['miniatura']}" if p.get("miniatura") else "",
            "_ts": p.get("ts", ""),
        })
    itens.sort(key=lambda i: i["_ts"], reverse=True)
    itens.sort(key=lambda i: simples(i["categoria"]))
    contagem = {}
    for i in itens:
        contagem[i["categoria"] or "(sem categoria)"] = contagem.get(i["categoria"] or "(sem categoria)", 0) + 1
        del i["_ts"]
    salvar(ARQ_EXPORT, {"exportado_em": f"{datetime.now():%d/%m/%Y %H:%M}",
                        "total": len(itens), "categorias": contagem, "itens": itens})


# ---------- HTML ----------

MODELO = r"""<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Meu mural do Instagram</title><style>
:root{color-scheme:light dark;--fundo:#eef1f4;--caixa:#fff;--texto:#1d2733;--cor:#b0286b}
@media(prefers-color-scheme:dark){:root{--fundo:#1b222b;--caixa:#26303b;--texto:#e8edf2;--cor:#ff8fc2}}
body{font:16px/1.4 "Segoe UI",sans-serif;background:var(--fundo);color:var(--texto);max-width:1100px;margin:auto;padding:20px}
h1{margin:0} small{opacity:.7;font-weight:normal}
.topo{position:sticky;top:0;background:var(--fundo);padding:8px 0;z-index:5}
.linha{margin-top:8px}
.topo label{margin-right:14px;cursor:pointer}
#q{width:100%;box-sizing:border-box;font:inherit;padding:10px;margin-top:8px}
#cat,#fcat{font:inherit;padding:6px;width:190px}
a{color:var(--cor)}
details.u{margin:22px 0 10px}
details.u>summary{font-size:1.3em;font-weight:bold;color:var(--cor);cursor:pointer;margin-bottom:8px}
.grade{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px}
.p{background:var(--caixa);border-radius:8px;overflow:hidden}
.p img{width:100%;aspect-ratio:1;object-fit:cover;display:block}
.sem{aspect-ratio:1;display:flex;align-items:center;justify-content:center;opacity:.6;font-size:.85em}
.corpo{display:block;color:inherit;text-decoration:none}
.corpo:hover,.corpo:focus{outline:2px solid var(--cor)}
.barra{display:flex;justify-content:space-between;align-items:center;padding:4px 6px;font-size:.8em}
button{font:inherit;cursor:pointer;padding:2px 8px;border-radius:6px;border:1px solid var(--cor);background:none;color:var(--cor)}
.p.gostei .g{background:var(--cor);color:#fff}
.catlinha{padding:0 6px 6px}
.chip{cursor:pointer;font-size:.75em;border:1px dashed var(--cor);border-radius:10px;padding:0 8px;color:var(--cor)}
.p:not(.gostei) .catlinha,.p.descartado .catlinha{display:none}
.desfazer{display:none;padding:30px 8px;text-align:center;font-size:.85em;opacity:.8}
.p.descartado .corpo,.p.descartado .barra{display:none}
.p.descartado .desfazer{display:block}
.vazio{opacity:.7}
</style>
<div class="topo"><h1>Meu mural do Instagram</h1>
<div>Atualizado em __DATA__ · <a href="/exportar" download="mural_exportacao.json">⬇ Exportar JSON dos ♥</a></div>
<div class="linha">Mostrar:
<label><input type="radio" name="m" value="novo" checked onchange="aplicar()"> Para ver</label>
<label><input type="radio" name="m" value="gostei" onchange="aplicar()"> Gostei</label>
<label><input type="radio" name="m" value="todos" onchange="aplicar()"> Todos</label></div>
<div class="linha">Categoria para os ♥: <input id="cat" list="cats" placeholder="ex.: Natal" oninput="lembrar()">
<datalist id="cats">__CATS__</datalist>
&nbsp; Ver só a categoria: <select id="fcat" onchange="aplicar()"><option value="">(todas)</option>__FCATS__</select></div>
<input type="text" id="q" placeholder="Filtrar por perfil ou legenda" oninput="aplicar()"></div>
__CORPO__
<script>
const s=t=>t.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g,'');
const $c=()=>document.getElementById('cat');
const AVISO='Abra a página pelo programa (a janela dele precisa estar aberta).';
function lembrar(){try{localStorage.setItem('cat',$c().value)}catch(e){}}
function registrar(c){
  if(!c)return;
  const dl=document.getElementById('cats');
  if([...dl.options].some(o=>o.value==c))return;
  const o=document.createElement('option');o.value=c;dl.appendChild(o);
  const o2=document.createElement('option');o2.textContent=c;document.getElementById('fcat').appendChild(o2);
}
function aplicar(){
  const m=document.querySelector('input[name=m]:checked').value;
  try{localStorage.setItem('modo',m)}catch(e){}
  const q=s(document.getElementById('q').value);
  const fc=document.getElementById('fcat').value;
  document.querySelectorAll('.p').forEach(p=>{
    const g=p.classList.contains('gostei');
    const ok=(m=='todos'||(m=='gostei'&&g)||(m=='novo'&&!g))&&(!fc||p.dataset.cat==fc)&&p.dataset.t.includes(q);
    p.style.display=(p.classList.contains('descartado')||ok)?'':'none';
  });
}
async function chamar(el,rota,extra){
  const p=el.closest('.p');
  const r=await fetch('/'+rota+'?id='+encodeURIComponent(p.dataset.id)+'&user='+encodeURIComponent(p.dataset.user)+(extra||''));
  return [p,await r.text()];
}
async function gostei(b){
  const p=b.closest('.p');
  let extra='';
  if(!p.classList.contains('gostei')){
    const c=$c().value.trim();
    if(!c){alert('Escreva a categoria no campo do topo antes de marcar ♥.');$c().focus();return}
    extra='&cat='+encodeURIComponent(c);
  }
  try{
    const [,r]=await chamar(b,'gostei',extra);
    if(r.startsWith('1')){
      const c=r.slice(2);
      p.classList.add('gostei');p.dataset.cat=c;
      p.querySelector('.chip').textContent=c||'(sem categoria)';registrar(c);
    }else{p.classList.remove('gostei');p.dataset.cat=''}
    aplicar();
  }catch(e){alert(AVISO)}
}
async function trocar(el){
  const p=el.closest('.p');
  const n=prompt('Categoria deste post:',p.dataset.cat||$c().value);
  if(n===null||!n.trim())return;
  const c=n.trim();
  try{await chamar(el,'categoria','&cat='+encodeURIComponent(c));p.dataset.cat=c;el.textContent=c;registrar(c);aplicar()}
  catch(e){alert(AVISO)}
}
async function descartar(b){
  try{const [p]=await chamar(b,'descartar');p.classList.remove('gostei');p.dataset.cat='';p.classList.add('descartado');aplicar()}
  catch(e){alert(AVISO)}
}
async function restaurar(a){
  try{const [p]=await chamar(a,'restaurar');p.classList.remove('descartado');aplicar()}
  catch(e){alert(AVISO)}
}
try{
  const m=localStorage.getItem('modo');
  if(m){const r=document.querySelector('input[name=m][value='+m+']');if(r)r.checked=true}
  $c().value=localStorage.getItem('cat')||'';
}catch(e){}
aplicar();
</script></html>"""


def cartao(p, usuario):
    e = html.escape
    m = MARCAS["gostei"].get(p["id"])
    cat = m.get("categoria", "") if m else ""
    legenda = p.get("legenda", "")
    if p.get("miniatura"):
        img = f'<img loading="lazy" alt="" src="/midia/{quote(p["miniatura"])}">'
    else:
        img = '<div class="sem">sem miniatura</div>'
    tipo = " 🎬" if p.get("video") else ""
    busca = e(simples(legenda + " " + usuario + " " + cat))
    dica = e(" ".join(legenda.split())[:200])
    return (f'<div class="p{" gostei" if m else ""}" data-id="{e(p["id"])}" '
            f'data-user="{e(usuario)}" data-cat="{e(cat)}" data-t="{busca}">'
            f'<a class="corpo" target="_blank" href="https://www.instagram.com/p/{e(p["id"])}/" title="{dica}">{img}</a>'
            f'<div class="barra"><span>{e(p["data"])}{tipo}</span><span>'
            f'<button class="g" title="Gostei" onclick="gostei(this)">♥</button> '
            f'<button class="d" title="Descartar para sempre" onclick="descartar(this)">✕</button></span></div>'
            f'<div class="catlinha"><span class="chip" title="Clique para trocar a categoria" '
            f'onclick="trocar(this)">{e(cat or "(sem categoria)")}</span></div>'
            f'<div class="desfazer">descartado · <a href="#" onclick="restaurar(this);return false">desfazer</a></div>'
            f'</div>')


def gerar_html():
    e = html.escape
    corpo = ""
    for usuario in PERFIS:
        d = POSTS.get(usuario)
        if not d:
            corpo += f'<p class="vazio">@{e(usuario)}: ainda sem miniaturas. Use "Buscar" no programa.</p>'
            continue
        posts = sorted((p for p in d["posts"] if p["id"] not in MARCAS["descartados"]),
                       key=lambda p: p.get("ts", ""), reverse=True)
        para_ver = sum(1 for p in posts if p["id"] not in MARCAS["gostei"])
        gostei = len(posts) - para_ver
        corpo += (f'<details open class="u"><summary>{e(d["nome"])} <small>@{e(usuario)} · '
                  f'{para_ver} para ver · {gostei} gostei</small></summary>'
                  f'<div class="grade">{"".join(cartao(p, usuario) for p in posts)}</div></details>')
    if not corpo:
        corpo = "<p>Ainda nenhum perfil cadastrado.</p>"
    cats = sorted({m.get("categoria", "") for m in MARCAS["gostei"].values() if m.get("categoria")}, key=simples)
    pagina = (MODELO.replace("__CORPO__", corpo)
                    .replace("__CATS__", "".join(f'<option value="{e(c)}">' for c in cats))
                    .replace("__FCATS__", "".join(f"<option>{e(c)}</option>" for c in cats))
                    .replace("__DATA__", f"{datetime.now():%d/%m/%Y %H:%M}"))
    ARQ_HTML.write_text(pagina, encoding="utf-8")


def marcar(rota, codigo, usuario, categoria=""):
    """gostei (liga/desliga, com categoria), categoria (troca), descartar, restaurar.
    Tudo fica salvo em mural_marcas.json e os ♥ também em mural_exportacao.json."""
    resposta = "ok"
    with TRAVA:
        if rota == "gostei":
            if codigo in MARCAS["gostei"]:
                del MARCAS["gostei"][codigo]
                resposta = "0"
            else:
                MARCAS["gostei"][codigo] = {"usuario": usuario, "categoria": categoria.strip(),
                                            "quando": f"{datetime.now():%Y-%m-%d %H:%M}"}
                resposta = "1|" + categoria.strip()
        elif rota == "categoria":
            if codigo in MARCAS["gostei"]:
                MARCAS["gostei"][codigo]["categoria"] = categoria.strip()
        elif rota == "descartar":
            MARCAS["gostei"].pop(codigo, None)
            MARCAS["descartados"][codigo] = usuario
        elif rota == "restaurar":
            MARCAS["descartados"].pop(codigo, None)
        salvar(ARQ_MARCAS, MARCAS)
    exportar()
    gerar_html()
    return resposta


# ---------- servidor local (botões e miniaturas da página) ----------

class Pedido(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def responder(self, corpo, tipo="text/plain; charset=utf-8"):
        dados = corpo if isinstance(corpo, bytes) else corpo.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        rota = u.path.strip("/")
        if u.path == "/":
            self.responder(ARQ_HTML.read_text(encoding="utf-8"), "text/html; charset=utf-8")
        elif u.path.startswith("/midia/"):
            arq = (PASTA_MINIATURAS / unquote(u.path[len("/midia/"):])).resolve()
            if PASTA_MINIATURAS.resolve() in arq.parents and arq.is_file():
                self.responder(arq.read_bytes(), "image/jpeg")
            else:
                self.send_error(404)
        elif rota == "exportar":
            exportar()
            self.responder(ARQ_EXPORT.read_text(encoding="utf-8"), "application/json; charset=utf-8")
        elif rota in ("gostei", "categoria", "descartar", "restaurar"):
            self.responder(marcar(rota, q.get("id", ""), q.get("user", ""), q.get("cat", "")))
        else:
            self.send_error(404)


def iniciar_servidor():
    global PORTA
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORTA), Pedido)
    except OSError:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Pedido)
        PORTA = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()


# ---------- janela ----------

class App:
    def __init__(self, raiz):
        self.raiz = raiz
        raiz.title("Mural do Instagram")
        q = ttk.Frame(raiz, padding=14)
        q.pack(fill="both", expand=True)
        q.columnconfigure(0, weight=1)
        q.rowconfigure(1, weight=1)

        ttk.Label(q, text="Perfis cadastrados").grid(sticky="w")
        self.lista = tk.Listbox(q, height=10, width=70)
        self.lista.grid(row=1, column=0, columnspan=2, sticky="nsew")
        self.novo = ttk.Entry(q)
        self.novo.grid(row=2, column=0, sticky="ew", pady=4)
        self.novo.bind("<Return>", lambda _: self.adicionar())
        ttk.Button(q, text="Adicionar perfil", command=self.adicionar).grid(row=2, column=1, sticky="ew")
        ttk.Label(q, text="(cole o link do perfil, ou @usuario)").grid(row=3, column=0, sticky="w")
        ttk.Button(q, text="Remover selecionado", command=self.remover).grid(row=3, column=1, sticky="ew")

        extra = ttk.Frame(q)
        extra.grid(row=4, columnspan=2, sticky="w", pady=(12, 0))
        ttk.Label(extra, text="Quantas miniaturas por perfil nesta busca:").pack(side="left")
        self.maximo = tk.IntVar(value=20)
        ttk.Spinbox(extra, from_=1, to=2000, increment=5, width=6, textvariable=self.maximo).pack(side="left", padx=(4, 16))
        ttk.Label(extra, text="Seu login (opcional):").pack(side="left")
        self.login = tk.StringVar(value=CONFIG.get("login", ""))
        ttk.Entry(extra, width=18, textvariable=self.login).pack(side="left", padx=4)

        self.botao = ttk.Button(q, text="Buscar miniaturas de todos os perfis", command=lambda: self.buscar(False))
        self.botao.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        self.botao2 = ttk.Button(q, text="Só do perfil selecionado", command=lambda: self.buscar(True))
        self.botao2.grid(row=5, column=1, sticky="ew", pady=(8, 0))

        self.antigos = tk.BooleanVar()
        ttk.Checkbutton(q, text="Buscar também posts mais antigos (e completar o que ficou faltando)",
                        variable=self.antigos).grid(row=6, sticky="w", pady=(6, 0))
        ttk.Button(q, text="Abrir mural", command=self.abrir).grid(row=6, column=1, sticky="ew", pady=(6, 0))

        self.status = ttk.Label(q, text="Deixe esta janela aberta para os botões ♥ e ✕ do mural funcionarem.")
        self.status.grid(row=7, columnspan=2, sticky="w", pady=(8, 0))
        self.mostrar()

    def abrir(self):
        webbrowser.open(f"http://127.0.0.1:{PORTA}/")

    def mostrar(self):
        self.lista.delete(0, "end")
        for usuario in PERFIS:
            self.lista.insert("end", "@" + usuario)

    def adicionar(self):
        usuario = usuario_de(self.novo.get())
        if not usuario:
            messagebox.showwarning("Falta algo", "Informe o perfil (link ou @usuario).")
            return
        if usuario not in PERFIS:
            PERFIS.append(usuario)
        salvar(ARQ_PERFIS, PERFIS)
        self.novo.delete(0, "end")
        self.mostrar()
        gerar_html()

    def remover(self):
        sel = self.lista.curselection()
        if sel:
            del PERFIS[sel[0]]
            salvar(ARQ_PERFIS, PERFIS)
            self.mostrar()
            gerar_html()

    def buscar(self, so_selecionado):
        if str(self.botao["state"]) == "disabled":
            return
        perfis = list(PERFIS)
        if so_selecionado:
            sel = self.lista.curselection()
            if not sel:
                messagebox.showwarning("Falta algo", "Clique num perfil da lista primeiro.")
                return
            perfis = [self.lista.get(sel[0]).lstrip("@")]
        if not perfis:
            messagebox.showwarning("Falta algo", "Cadastre pelo menos um perfil.")
            return
        try:
            maximo = max(1, int(self.maximo.get()))
        except (tk.TclError, ValueError):
            maximo = 20
        CONFIG["login"] = self.login.get().strip()
        salvar(ARQ_CONFIG, CONFIG)
        self.botao["state"] = "disabled"
        self.botao2["state"] = "disabled"
        threading.Thread(target=self.trabalhar, daemon=True,
                         args=(perfis, self.antigos.get(), maximo, CONFIG["login"])).start()

    def avisar(self, texto):
        self.raiz.after(0, lambda: self.status.config(text=texto))

    def trabalhar(self, perfis, antigos, maximo, login):
        avisos, total, com_mais = [], 0, 0
        try:
            for i, usuario in enumerate(perfis, 1):
                self.avisar(f"Lendo @{usuario} ({i} de {len(perfis)})... pode demorar um pouco")
                try:
                    antes = len(POSTS.get(usuario, {}).get("posts", []))
                    dados, erro, atingiu = ler_perfil(usuario, POSTS.get(usuario), maximo, antigos, login, self.avisar)
                    with TRAVA:
                        POSTS[usuario] = dados
                        salvar(ARQ_POSTS, POSTS)
                    total += len(dados["posts"]) - antes
                    com_mais += 1 if atingiu else 0
                    if erro:
                        avisos.append(f"@{usuario}: {erro}{dica_erro(erro)}")
                except ImportError:
                    raise RuntimeError("Falta instalar: py -m pip install -U instaloader")
                except Exception as erro:
                    avisos.append(f"@{usuario}: {erro}{dica_erro(erro)}")
                gerar_html()
            self.raiz.after(0, self.abrir)
            resumo = f"Pronto: {total} miniatura(s) nova(s). {len(avisos)} perfil(is) com erro."
            if com_mais:
                resumo += (f" {com_mais} perfil(is) ainda têm posts não baixados: "
                           f"busque de novo para pegar mais.")
            if avisos:
                resumo += " " + avisos[0].replace("\n", " ")[:200]
            self.avisar(resumo)
        except Exception as erro:
            self.avisar(str(erro))
        finally:
            self.raiz.after(0, lambda: (self.botao.config(state="normal"), self.botao2.config(state="normal")))


if __name__ == "__main__":
    exportar()
    gerar_html()
    iniciar_servidor()
    janela = tk.Tk()
    App(janela)
    janela.mainloop()
