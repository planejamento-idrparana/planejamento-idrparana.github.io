"""Gera as versões públicas dos relatórios situacionais em relatorios/.

Os originais (uso interno) ficam em E:\\ e não são alterados. Este script copia cada
relatório, remove dados pessoais de terceiros e trava se sobrar algum identificador.

Uso: py -3 tools/publicar_relatorios.py
"""
import json
import random
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "relatorios"
E = Path("E:/")
DEC = json.JSONDecoder()

# Município com menos produtores que isto não aparece: o total já diria a situação de uma pessoa.
MINIMO = 3
PESSOA = re.compile(r"\d{11}|@|^\d{2}\.\d{3}\.\d{3} ")  # CPF no nome, e-mail ou padrão MEI
# Só formas que indicam pessoa jurídica. "Serviços", "comércio" e afins ficam de fora: empresário
# individual registra o próprio nome assim ("Fulano de Tal Serviços").
PJ = re.compile(r"\b(LTDA|LIMITADA|S\.A\b|S/A\b|SA$|S/?S\b|SOCIEDADE|COOPERATIVA|COOP\b|ASSOCIA|SINDICATO|FUNDA[CÇ]|"
                r"INSTITUTO|COMPANHIA|CIA\b|CONSORCIO|CONDOMINIO|IGREJA|PREFEITURA|MUNICIPIO|"
                r"UNIVERSIDADE|FEDERACAO)", re.I)


def json_em(texto: str, marcador: str):
    """Localiza o literal JSON logo após `marcador` e devolve (objeto, início, fim)."""
    m = re.search(re.escape(marcador.strip()).replace(r"\ ", r"\s*") + r"\s*", texto)
    assert m, f"marcador ausente: {marcador}"
    i = m.end()
    obj, n = DEC.raw_decode(texto[i:])
    return obj, i, i + n


def troca(texto: str, marcador: str, fn) -> str:
    obj, i, j = json_em(texto, marcador)
    return texto[:i] + json.dumps(fn(obj), ensure_ascii=False, separators=(",", ":")) + texto[j:]


def norma(s: str) -> str:
    return re.sub(r"[^A-Z ]", "", unicodedata.normalize("NFD", (s or "").upper()).replace("-", " ")).strip()


def edita(t: str, *pares: tuple) -> str:
    for de, para in pares:
        assert t.count(de) == 1, f"esperava 1x, achei {t.count(de)}x: {de[:70]}"
        t = t.replace(de, para)
    return t


def leite(t: str) -> str:
    """Nenhuma informação de produtor individual sai na página: só totais por regional, município
    (com 3 ou mais produtores), situação e laticínio. Os totais exibidos são os do original."""
    if not t.lstrip().lower().startswith("<!doctype"):  # a versão de revisão é um fragmento
        t = ('<!doctype html>\n<meta charset="utf-8">\n'
             '<meta name="viewport" content="width=device-width, initial-scale=1">\n' + t)
    t = sem_revisao(t)
    prods = json_em(t, "const DATA =")[0]["produtores"]
    cob = json_em(t, "const MUNCOV =")[0]
    mapa = {m["cod"]: m for m in json_em(t, "const MUNMAP =")[0]["municipios"]}
    cod = {norma(m["nome"]): c for c, m in mapa.items()}
    ativo = re.search(r"const REC_ATIVO = '([^']+)'", t)[1]

    # Municípios a ocultar, pelas duas bases. Se só um da regional ficasse oculto, daria para
    # descobri-lo subtraindo os demais do total: oculta também o segundo menor.
    n = Counter(cod[norma(p["municipio"])] for p in prods if norma(p["municipio"]) in cod)
    tam = {c: min(x for x in (n[c], cob.get(c, {}).get("total", 0)) if x) for c in set(n) | set(cob) if n[c] or cob.get(c, {}).get("total")}
    ocultos = {c for c, x in tam.items() if x < MINIMO}
    for nucleo in {m["nucleo"] for m in mapa.values()}:
        daqui = sorted((c for c in tam if mapa[c]["nucleo"] == nucleo), key=lambda c: (tam[c], c))
        if sum(c in ocultos for c in daqui) == 1 and len(daqui) > 1:
            ocultos.add(daqui[1])

    classe = lambda p: "g" if p["recencia"] == ativo else "a" if p["atendido"] else "c"
    horas_classe, horas_nucleo, atendidos = Counter(), Counter(), Counter()
    for p in prods:
        h = float(p["horas"] or 0)
        horas_classe[classe(p)] += h
        horas_nucleo[p["nucleo"]] += h
        atendidos[p["nucleo"]] += bool(p["atendido"])

    rnd, lats = random.Random(42), defaultdict(list)
    for p in prods:
        lats[p["nucleo"]].append(p["laticinios"])
    for v in lats.values():
        rnd.shuffle(v)  # o laticínio só é contado por regional: desfaz o vínculo com o município

    def linha(p):
        c = cod.get(norma(p["municipio"]))
        return {"nucleo": p["nucleo"], "municipio": mapa[c]["nome"] if c and c not in ocultos else "",
                "atendido": bool(p["atendido"]), "recencia": ativo if classe(p) == "g" else None,
                "laticinios": lats[p["nucleo"]].pop(),
                "horas": horas_nucleo[p["nucleo"]] / atendidos[p["nucleo"]] if p["atendido"] else 0}  # média da regional

    linhas = sorted((linha(p) for p in prods), key=lambda r: json.dumps([r["nucleo"], r["municipio"], r["atendido"], r["recencia"]]))
    total_atend = sum(int(p["n_atend"] or 0) for p in prods)
    t = troca(t, "const DATA =", lambda d: {**d, "produtores": linhas})
    t = troca(t, "const MUNCOV =", lambda m: {c: v for c, v in m.items() if c not in ocultos})
    t = troca(t, "const GRP =", lambda g: {**g, "grupos": [{**{k: v for k, v in x.items() if k != "gkey"}, "nome": x["nome"] or "Grupo sem nome no cadastro"}
                                                    for x in g["grupos"]]})  # gkey traz o registro do extensionista
    t = troca(t, "const PROFILES =", lambda p: None)
    # A página somava os municípios para chegar à regional; com os pequenos ocultos, a soma vai pronta.
    regional = {}
    for c, v in cob.items():
        a = regional.setdefault(mapa[c]["nucleo"], {"nome": mapa[c]["nucleo"], "total": 0, "atend": 0, "grupo": 0})
        for k in ("total", "atend", "grupo"):
            a[k] += v.get(k) or 0
    t, k = re.subn(r"var PORNUCLEO = \(function \(\) \{.*?\n  \}\)\(\);", lambda _: "var PORNUCLEO = {};\n  "
                   + json.dumps(list(regional.values()), ensure_ascii=False) + ".forEach(function (a) { PORNUCLEO[chave(a.nome)] = a; });", t, flags=re.S)
    assert k == 1
    i = t.index('id="profcard"')
    t = t[:t.rindex("<section", 0, i)] + t[t.index("</section>", i) + len("</section>"):]
    t = re.sub(r"const REC_ATIVO_LOCAL = '[^']+'|var REC_ATIVO_LOCAL = '[^']+'", f"var REC_ATIVO_LOCAL = '{ativo}'", t)
    t, k = re.subn(r"const TOTAL_ATEND = prod\.reduce\([^\n]*", f"const TOTAL_ATEND = {total_atend};", t)
    t, j = re.subn(r"const segHoras = g => [^\n]*", "const segHoras = g => (" + json.dumps({c: round(horas_classe[c], 1) for c in "gac"}) + ")[g];", t)
    assert (k, j) == (1, 1)
    return edita(
        t,
        ("else h+='sem '+MUNNOUN+' do programa';", f"else h+='sem '+MUNNOUN+' do programa, ou com número pequeno demais para divulgar';"),
        ("'<br>sem produtores do programa'", "'<br>sem produtores do programa, ou com número pequeno demais para divulgar'"),
        ("municípios com produtores`", "municípios com dado divulgado`"),
        ("por não terem município identificável no '\n          + 'cadastro do programa.", "por não terem município identificável no '\n          + 'cadastro do programa ou por estarem em municípios com poucos produtores, não divulgados."),
        ("Municípios em cinza não possuem produtores do programa.", "Municípios em cinza não possuem produtores do programa ou têm poucos, e por isso não são divulgados."))


def sem_revisao(t: str) -> str:
    """Tira a faixa "Versão para revisão" (fluxo de comentários do Claude), que é interna."""
    t2, n = re.subn(r'\s*<div class="revbar">.*?</p>\s*</div>', "", t, count=1, flags=re.S)
    return t2 if n else t


def compra_direta(t: str) -> str:
    # nomes de representantes e de servidores (gestor e fiscal), protocolo e número do CAF
    # não são usados pela página; organizações (pessoas jurídicas) e valores ficam
    fora = ("representante", "gestor", "fiscal", "protocolo", "contrato", "caf_nr")

    def dados(d):
        return {**d, "cooperativas": [{k: v for k, v in c.items() if k not in fora}
                                      for c in d["cooperativas"]]}

    t = sem_revisao(t)
    t = troca(t, "const DATA =", dados)
    return t.replace(" — v6</title>", "</title>")


ANOTACOES = {
    "Indicação de Interessadas": "Interesse em jardinagem e floricultura",
    "Projeto de Paisagismo do": "Intercâmbio sobre projeto de paisagismo",
    "Abacate Tokushima": "Visita a viveiro de mudas de abacate",
}


def plantas(t: str) -> str:
    def cnpj(c):
        # só pessoa jurídica identificável mantém nome e CNPJ
        regs = [r if PJ.search(r[1]) and not PESSOA.search(f"{r[1]} {r[2]}") else ["", "", "", *r[3:]]
                for r in c["registros"]]
        return {**c, "registros": regs}

    def renasem(r):
        def pj(x):
            return "*" not in x["doc"] and PJ.search(x["nome"]) and not PESSOA.search(x["nome"])
        regs = [x if pj(x) else {**x, "doc": "", "cod": "", "nome": "Pessoa física ou empresário individual"}
                for x in r["registros"]]
        return {**r, "registros": regs}

    def getec(g):
        # anotação livre do extensionista: troca as que citam pessoas (todas foram lidas em 2026-12-15)
        def limpa(x):
            for trecho, novo in ANOTACOES.items():
                if trecho in x["observ"]:
                    return {**x, "observ": novo}
            return x
        return {**g, "atendOrnamentais": [limpa(x) for x in g["atendOrnamentais"]]}

    t = troca(t, '"getec":', getec)
    t = troca(t, '"cnpj":', cnpj)
    t = troca(t, '"renasem":', renasem)
    return t.replace("sem informação de sócios ou pessoas físicas além do que consta nos "
                     "cadastros públicos",
                     "sem nomes ou documentos de pessoas físicas e empresários individuais")


def xeta(t: str) -> str:
    # nomes de servidores e produtividade individual saem; fica o papel
    trocas = {
        "Genivaldo Pestana (Técnico Agrícola, responsável) e Bruno dos Santos Paschoal":
            "2 técnicos do escritório local",
        "Carlos Roberto Marcolino (70 dos 110), Ana Carolina Bertolaccini, Fernando Cesar Machado":
            "3 extensionistas da unidade",
    }
    for a, b in trocas.items():
        assert a in t, f"trecho não encontrado: {a[:30]}"
        t = t.replace(a, b)
    return t


def getec(t: str) -> str:
    # só totais por regional/programa; tiram-se nomes de tabelas do banco e a menção à conta
    trocas = {
        " com a conta do autor": "",
        " (<code>tb_sap3_1</code>: equivalente técnico, extensionista, município e programa, por ano)": "",
        " (<code>tb_pro</code>)": "",
        "Assessoria de Planejamento": "Departamento de Planejamento",
    }
    for a, b in trocas.items():
        t = t.replace(a, b)
    assert "tb_" not in t and "conta do autor" not in t
    return t


# Foto ilustrativa da capa (relatorios/img/<destino sem .html>.jpg), para os relatórios que
# não trazem foto própria. Todas do Wikimedia Commons; a licença exige autor e licença na legenda.
COMMONS = "https://commons.wikimedia.org/wiki/File:"
FOTOS = {
    "leite-das-criancas.html": ("Vacas holandesas pastando em campo aberto.",
        "Black-and-white_cows_in_a_open_field.jpg", "Tom Igodt", "CC BY 4.0"),
    "leite-das-criancas-safra-2025-26.html": ("Vacas leiteiras em pastagem.",
        "Holstein_Cow_Grazing_01.jpg", "Carolyn Parsons", "CC BY-SA 4.0"),
    "compra-direta-2025-26.html": ("Caixas de tomate, pimentão e limão em feira de produtores orgânicos.",
        "Fotorreportagem_Feira_do_produtor_orgânico_(41858846635).jpg", "Governo do Estado de São Paulo", "CC BY 2.0"),
    "eventos-ater-2026-s1.html": ("Extensionistas rurais em atividade com um grupo de apicultores.",
        "Ass_Tec.jpg", "Sidineis", "CC BY-SA 4.0"),
    "agroecologia-organicos.html": ("Cultivo orgânico certificado de hortaliças no norte do Paraná.",
        "Produção_orgânica_certificada_de_hortaliças.JPG", "Mussangui", "CC BY-SA 3.0"),
    "ater-idosos.html": ("Agricultor idoso em um trator antigo, no campo.",
        "Elderly_farmer_sits_on_vintage_tractor_in_sunny_countryside_field.jpg", "Shixart1985", "CC BY 2.0"),
    "plantas-ornamentais.html": ("Cultivo de gérberas em estufa.",
        "Gerbera_cultivation.JPG", "Johann.rademeyer", "CC BY-SA 3.0"),
    "getec-ater-2018-2026.html": ("Assistência técnica a um produtor rural na horta.",
        "Assistência_técnica_(16077577977).jpg", "Sergio Amaral/MDS", "CC BY-SA 2.0"),
    "getec-equivalente-tecnico-2018-2026.html": ("Pesquisador avalia uma lavoura de batata.",
        "Kartoffelforschung_gross.jpg", "Bruce Fritz/USDA", "domínio público"),
}
FOTO_CSS = """
/* capa com foto ilustrativa (tools/publicar_relatorios.py) */
.mast-grid{display:grid;grid-template-columns:minmax(0,1.32fr) minmax(0,1fr);gap:44px;align-items:stretch}
.mast-text{min-width:0}
.mast-photo{margin:0;display:flex;flex-direction:column;min-width:0}
.mast-photo img{width:100%;height:100%;min-height:270px;object-fit:cover;display:block;
  border-radius:10px;border:1px solid var(--line,#ddd);background:var(--gray-l,#eee)}
.mast-photo figcaption{font-size:11.5px;line-height:1.45;color:var(--mut,#666);margin-top:9px;
  padding-left:11px;border-left:2px solid var(--green,#2e7d32)}
.mast-photo figcaption a{color:inherit}
@media(max-width:860px){
  .mast-grid{grid-template-columns:1fr;gap:26px}
  .mast-photo{order:-1}
  .mast-photo img{min-height:0;aspect-ratio:16/9}
}
"""


def com_foto(nome: str, t: str) -> str:
    """Põe a foto ilustrativa ao lado do título da capa. Idempotente."""
    if nome not in FOTOS or 'class="mast-photo"' in t:
        return t
    alt, arq, autor, lic = FOTOS[nome]
    m = re.search(r"<header[^>]*>", t)
    fim = t.index('<div class="meta', m.end())
    figura = (f'<figure class="mast-photo"><img src="img/{nome[:-5]}.jpg" alt="{alt[:-1]}" loading="eager">'
              f'<figcaption>Foto ilustrativa: {alt[:-1].lower()[0]}{alt[1:-1]}. '
              f'<a href="{COMMONS}{arq}">{autor}</a>, {lic}, via Wikimedia Commons.</figcaption></figure>')
    t = (t[:m.end()] + '\n<div class="mast-grid"><div class="mast-text">' + t[m.end():fim].rstrip()
         + "\n</div>" + figura + "</div>\n" + t[fim:])
    if ".mast-photo img{" not in t:
        i = t.index("</style>")
        t = t[:i] + FOTO_CSS + t[i:]
    return t


RELATORIOS = {
    "leite-das-criancas.html": ("LC-CD/Relatorio_Leite_Criancas_IDR_v6_revisao.html", leite),
    "leite-das-criancas-safra-2025-26.html": ("LC-CD/Relatorio_Leite_Criancas_IDR_v6_safra_revisao.html", leite),
    "compra-direta-2025-26.html": ("LC-CD/Relatorio_Compra_Direta_IDR_v6.html", compra_direta),
    "eventos-ater-2026-s1.html": ("asplan/Relatorio_Eventos_GETEC_2026S1_IDR.html", None),
    "agroecologia-organicos.html": ("Agroecologia/Relatorio_Agroecologia_Organicos_IDR_padrao.html", None),
    "ater-idosos.html": ("Idosos/Relatorio_Idosos_ATER_IDR_padrao.html", None),
    "merenda-agricultura-familiar-caf.html": ("fundepar/Relatorio_Merenda_AF_CAF_IDR.html", None),
    "plantas-ornamentais.html": ("Plantas Ornamentais/Relatorio-Plantas-Ornamentais-Parana_padrao.html", plantas),
    "getec-ater-2018-2026.html": ("asplan/Relatorio_GETEC_2018-2026.html", getec),
    "getec-equivalente-tecnico-2018-2026.html": ("asplan/Equivalente_Tecnico_GETEC_2018-2026.html", getec),
    # Xetá: dados pessoais já tratados, mas o dossiê cita disputa fundiária e empresa;
    # só entra com aval da chefia
    # "herareka-xeta-paa-2026.html": ("Povos tradicionais/relatorio_herareka_xeta_PAA_2026.html", xeta),
}


def cpf_valido(s: str) -> bool:
    d = [int(c) for c in s]
    if len(set(d)) == 1:
        return False
    return all(sum(d[i] * (n + 1 - i) for i in range(n)) * 10 % 11 % 10 == d[n] for n in (9, 10))


def auditoria(nome: str, t: str) -> None:
    cpfs = [x for x in re.findall(r"(?<![\d.])\d{11}(?![\d.])", t) if cpf_valido(x)]
    cpfs += re.findall(r"(?<!\d)\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)", t)
    emails = [e for e in re.findall(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}", t) if "@1." not in e]
    chaves = re.findall(r'"(cpf|caf_nr|nis|telefone|email|representante|gestor|fiscal)"\s*:', t)
    nomes = re.findall(r"Genivaldo|Marcolino|Bertolaccini|Paschoal|Ripol", t)
    interno = re.findall(r"Versão(?:&nbsp;| )para(?:&nbsp;| )revisão|@claude|[Uu]so interno", t)
    erros = {k: len(v) for k, v in [("cpf", cpfs), ("email", emails), ("chaves", chaves),
                                    ("servidores", nomes), ("interno", interno)] if v}
    assert not erros, f"{nome}: dados pessoais remanescentes {erros}"


if __name__ == "__main__":
    import sys
    if "--so-fotos" in sys.argv:  # aplica só a capa com foto nas versões já publicadas
        for destino in FOTOS:
            p = OUT / destino
            p.write_text(com_foto(destino, p.read_text(encoding="utf-8")), encoding="utf-8")
            print(f"foto {destino}")
        sys.exit()
    OUT.mkdir(exist_ok=True)
    for destino, (origem, fn) in RELATORIOS.items():
        src = E / origem
        if not src.exists():
            print(f"FALTA {destino:42} <- {src}")
            continue
        t = src.read_text(encoding="utf-8")
        t = fn(t) if fn else t
        t = t.replace("ASPLAN", "DEPLAN")  # a assessoria passou a departamento
        t = com_foto(destino, t)
        auditoria(destino, t)
        (OUT / destino).write_text(t, encoding="utf-8")
        print(f"ok  {destino:42} {len(t) // 1024:>6} KB  <- {origem}")
