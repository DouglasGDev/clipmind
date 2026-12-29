/* Séries: episódios, história, elenco, cenários e ajustes. O endereço é `#serie/aba/episodio`. */
"use strict";

const estado = {
    lista: [], vozes: [], estilos: [], formatos: [], sotaques: [], gerador: null, criarVoz: false, copiarVoz: false,
    sid: "", serie: null, episodios: [], ganchos: [],
    aba: "episodios", episodio: null, rascunho: null,
    ideia: "", trabalhos: [], vistos: new Set(), voltas: 0,
};

const ABAS = [
    ["episodios", "Episódios", "claquete"], ["historia", "História", "historia"],
    ["personagens", "Elenco", "elenco"], ["cenarios", "Cenários", "cenario"], ["objetos", "Objetos", "objeto"],
    ["ajustes", "Ajustes", "ajustes"],
];
const base = () => `/api/series/${estado.sid}`;
const deitada = () => estado.serie?.formato === "horizontal";
const ativo = (t) => t.status === "na fila" || t.status === "rodando";
const numeroDe = (id) => Number(id.slice(2));

/* -------------------------------------------------------------- carregar */

async function carregarLista() {
    const dados = await api("/api/series");
    Object.assign(estado, {
        lista: dados.series, vozes: dados.vozes, estilos: dados.estilos,
        formatos: dados.formatos, sotaques: dados.sotaques || [], gerador: dados.gerador, criarVoz: dados.criar_voz, copiarVoz: dados.copiar_voz,
    });
    pintarLista();
    pintarStatus();
}

function aplicar(dados) {
    estado.serie = dados.serie;
    estado.episodios = dados.episodios;
    estado.ganchos = dados.ganchos_abertos;
}

const ir = (...partes) => {
    const alvo = `#${partes.filter(Boolean).join("/")}`;
    if (location.hash === alvo) rotear().catch(falhou);
    else location.hash = alvo;
};

async function rotear() {
    let [sid, aba, epId] = location.hash.slice(1).split("/");
    if (sid === "nova") {
        abrirNova();
        sid = "";
    }
    if (!estado.lista.some((s) => s.id === sid)) sid = estado.sid || estado.lista[0]?.id || "";
    if (sid !== estado.sid || (sid && !estado.serie)) {
        Object.assign(estado, { sid, serie: null, episodios: [], episodio: null, rascunho: null, ideia: "" });
        if (sid) aplicar(await api(base()));
    }
    if (estado.serie) {
        const padrao = estado.serie.personagens.length ? "episodios" : "personagens";
        estado.aba = ABAS.some(([id]) => id === aba) ? aba : padrao;
        if (estado.aba === "episodios" && epId) {
            if (estado.episodio?.id !== epId) {
                estado.rascunho = null;
                estado.episodio = await api(`${base()}/episodios/${epId}`).catch(() => null);
            }
        } else {
            estado.episodio = null;
            estado.rascunho = null;
        }
    }
    pintarLista();
    pintar();
}

async function recarregar() {
    await carregarLista();
    if (!estado.sid) return;
    aplicar(await api(base()));
    if (estado.episodio) {
        estado.episodio = await api(`${base()}/episodios/${estado.episodio.id}`).catch(() => null);
    }
    pintar();
}

/* ---------------------------------------------------------------- moldes */

function pintarLista() {
    $("#lista").innerHTML = estado.lista.map((s) => `
        <button type="button" class="item-serie ${s.id === estado.sid ? "ativa" : ""}" data-serie="${esc(s.id)}">
            <span class="capa">${s.capa ? `<img src="${esc(s.capa)}" alt="">` : icone("claquete", "22px")}</span>
            <span><b>${esc(s.nome)}</b><small>${s.episodios} ep · ${s.personagens} no elenco</small></span>
        </button>`).join("");
}

function pintar() {
    const s = estado.serie;
    if (!s) {
        $("#conteudo").innerHTML = `<div class="vazio">${icone("centelha", "56px")}
            <h3>Toda boa série começa com uma ideia</h3>
            <p>Dê um nome, escolha o estilo e monte o elenco. Depois é só dizer o que acontece no próximo episódio.</p>
            <button type="button" class="botao principal grande" data-nova-serie>${icone("centelha")}Criar minha primeira série</button></div>`;
        return;
    }
    const fundo = s.cenarios.find((c) => c.imagem)?.imagem || s.personagens.find((p) => p.imagem)?.imagem;
    const ultimo = [...estado.episodios].reverse().find((e) => e.resultado?.video);
    const estilo = estado.estilos.find((e) => e.texto === s.estilo)?.nome || "Estilo próprio";
    $("#conteudo").innerHTML = `
        <header class="faixa">
            ${fundo ? `<img class="fundo" src="${esc(fundo)}" alt="">` : ""}
            <div>
                <h2>${esc(s.nome)}</h2>
                <p>${esc(s.premissa || "Escreva a premissa em Ajustes: é ela que mantém a história no rumo.")}</p>
                <div class="selos">
                    <span class="selo">${esc(NOMES_FORMATO[s.formato] || s.formato)}</span>
                    <span class="selo">${esc(estilo)}</span>
                    <span class="selo">${estado.episodios.length} episódio(s)</span>
                </div>
            </div>
            <div class="faixa-lado">
                <div class="avatares">${s.personagens.map((p) =>
                    `<span style="border-color:${esc(p.cor)}" title="${esc(p.nome)}">${p.imagem ? `<img src="${esc(p.imagem)}" alt="">` : esc(p.nome[0])}</span>`).join("")}</div>
                <div style="display:flex;gap:10px;flex-wrap:wrap">
                    ${ultimo ? `<button type="button" class="botao" data-assistir="${esc(ultimo.id)}">${icone("play")}Assistir o último</button>` : ""}
                    <button type="button" class="botao principal" data-proximo>${icone("centelha")}Próximo episódio</button>
                </div>
            </div>
        </header>
        <div class="abas" role="tablist">${ABAS.filter(([id]) => id !== "objetos" || s.objetos).map(([id, nome, ic]) =>
            `<button type="button" role="tab" class="aba ${estado.aba === id ? "ativa" : ""}" data-aba="${id}">${icone(ic)}${nome}</button>`).join("")}</div>
        <section id="aba"></section>`;
    ({
        episodios: estado.episodio ? pintarEpisodio : pintarGaleria,
        historia: pintarHistoria, personagens: pintarElenco,
        cenarios: pintarCenarios, objetos: pintarObjetos, ajustes: pintarAjustes,
    })[estado.aba]();
}

/* ------------------------------------------------------ galeria e ideias */

// a API manda do mais novo ao mais antigo: vale o que está na fila ou, sem ele, o último
const trabalhoDe = (tipo, alvo) => {
    const meus = estado.trabalhos.filter(
        (t) => t.serie === estado.sid && t.tipo === tipo && (alvo === undefined || t.alvo === alvo));
    return meus.find(ativo) || meus[0];
};

function seloDoEpisodio(ep) {
    const trabalho = trabalhoDe("video", ep.id);
    if (trabalho && ativo(trabalho)) return ["quente", `${icone("espera")}Produzindo`];
    if (ep.resultado?.video) return ["ok", `${icone("certo")}Vídeo pronto`];
    if (!ep.validacao.ok) return ["erro", "Ajustar roteiro"];
    return ["", "Roteiro pronto"];
}

function cartaoDoEpisodio(ep) {
    const [classe, texto] = seloDoEpisodio(ep);
    return `<button type="button" class="poster ${deitada() ? "deitado" : ""}" data-ep="${esc(ep.id)}"
                ${ep.resultado?.video ? `data-previa="${esc(ep.resultado.video)}"` : ""}>
        ${ep.capa ? `<img src="${esc(ep.capa)}" alt="">` : ""}
        <span class="selo marca-estado ${classe}">${texto}</span>
        ${ep.resultado?.video ? `<span class="tocar">${icone("play")}</span>` : ""}
        <span class="legenda"><small>Episódio ${ep.numero}</small><b>${esc(ep.titulo)}</b></span>
    </button>`;
}

function caixaDoProximo() {
    const pendentes = estado.serie.historia.ideias.filter((i) => !i.usada_em);
    const roteiro = trabalhoDe("roteiro");
    const escrevendo = roteiro && ativo(roteiro);
    const semElenco = !estado.serie.personagens.length;
    return `<div class="cartao proximo" id="proximo">
        <h3>O que acontece no episódio ${estado.episodios.length + 1}?</h3>
        <textarea id="ideia" rows="2" placeholder="Jogue uma ideia: chega uma cliente com pressa antes da loja abrir…">${esc(estado.ideia)}</textarea>
        ${pendentes.length ? `<div class="escolhas">${pendentes.map((i, n) => `
            <label><input type="checkbox" data-usar="${esc(i.id)}" ${n < 3 ? "checked" : ""}> ${icone("ideia")}${esc(i.texto)}</label>`).join("")}</div>` : ""}
        ${estado.ganchos.length ? `<p class="gancho">${icone("fio")}Fios soltos: ${esc(estado.ganchos.join(" · "))}</p>` : ""}
        <div class="acoes">
            <button type="button" class="botao principal" data-novo="ia" ${semElenco || escrevendo ? "disabled" : ""}>${icone("centelha")}Escrever o episódio</button>
            <button type="button" class="botao fantasma" data-guardar-ideia>${icone("ideia")}Guardar a ideia</button>
            <button type="button" class="botao fantasma" data-novo="branco">${icone("lapis")}Escrever eu mesmo</button>
            <label class="suave">Segundos de vídeo <input id="segundos" type="number" min="5" max="600" value="65"></label>
        </div>
        ${semElenco ? '<p class="suave">Cadastre ao menos um personagem na aba Elenco.</p>' : ""}
        ${escrevendo ? `<p class="gancho">${icone("lapis")}Escrevendo o roteiro… ${esc(roteiro.progresso.at(-1) || "")}
            <button type="button" class="botao pequeno" data-cancelar="${esc(roteiro.id)}">Cancelar</button></p>` : ""}
    </div>`;
}

function caixaDaFila() {
    const faltam = estado.episodios.filter((e) => e.validacao.ok && !e.resultado?.video);
    if (!faltam.length) return "";
    const naFila = estado.trabalhos.filter((t) => t.tipo === "video" && t.serie === estado.sid && ativo(t));
    return `<div class="cartao fila-producao">
        <div><h3>${faltam.length} episódio(s) escrito(s) esperando vídeo</h3>
            <p class="suave">${naFila.length
                ? `${naFila.length} na fila, um de cada vez. Deixe o computador ligado e este programa aberto.`
                : "Cada um leva de 2 a 3 horas na placa. Dá para pôr todos na fila e deixar fazendo de noite."}</p></div>
        <button type="button" class="botao principal" data-produzir-todos ${naFila.length >= faltam.length ? "disabled" : ""}>
            ${icone("claquete")}Produzir todos</button>
    </div>`;
}

function pintarGaleria() {
    const episodios = [...estado.episodios].reverse();
    $("#aba").innerHTML = `${caixaDoProximo()}${caixaDaFila()}
        ${episodios.length
            ? `<div class="galeria ${deitada() ? "largo" : ""}">${episodios.map(cartaoDoEpisodio).join("")}</div>`
            : '<div class="vazio"><h3>Nenhum episódio ainda</h3><p>Escreva a primeira ideia acima e a história começa.</p></div>'}`;
}

/* ------------------------------------------------------- um episódio só */

const FASES = ["Vozes", "Desenho", "Animação", "Montagem"];

function andamentoDe(trabalho) {
    let fase = 0, fracao = 0.02;
    for (const linha of trabalho.progresso) {
        const quadro = linha.match(/^quadro (\d+)\/(\d+)/);
        const movimento = linha.match(/^(?:movimento|fala) (\d+)\/(\d+)/);
        if (linha.startsWith("vozes")) [fase, fracao] = [0, 0.04];
        else if (/^(desenhando|redesenhando|ficha|cenário)/.test(linha)) [fase, fracao] = [1, Math.max(fracao, 0.06)];
        else if (quadro) [fase, fracao] = [1, 0.08 + 0.17 * (quadro[1] / quadro[2])];
        else if (movimento) [fase, fracao] = [2, 0.25 + 0.65 * ((movimento[1] - 1) / movimento[2])];
        else if (linha.startsWith("montando")) [fase, fracao] = [3, 0.92];
    }
    return { fase, fracao };
}

function cartaoDeAndamento(trabalho) {
    if (!trabalho || trabalho.status === "pronto") return "";
    const { fase, fracao } = andamentoDe(trabalho);
    const minutos = trabalho.iniciado_em
        ? Math.round(((trabalho.terminado_em || Date.now() / 1000) - trabalho.iniciado_em) / 60) : 0;
    const titulos = { "na fila": "Na fila", rodando: "Produzindo seu episódio", erro: "A produção parou", cancelado: "Produção cancelada" };
    return `<div class="cartao andamento">
        <h3>${titulos[trabalho.status] || esc(trabalho.status)}${minutos ? ` · ${minutos} min` : ""}</h3>
        ${ativo(trabalho) ? `<div class="fases">${FASES.map((nome, i) => {
            const atual = i === fase && trabalho.status === "rodando";
            const sinal = i < fase ? icone("certo") : atual ? icone("espera") : "";
            return `<span class="fase ${i < fase ? "feita" : atual ? "agora" : ""}">${sinal}${nome}</span>`;
        }).join("")}</div>
            <div class="barra"><i style="width:${Math.round(fracao * 100)}%"></i></div>` : ""}
        ${trabalho.erro ? `<p class="selo erro" style="border-radius:12px">${esc(trabalho.erro)}</p>` : ""}
        <pre class="registro">${esc(trabalho.progresso.join("\n"))}</pre>
        ${ativo(trabalho) ? `<p class="suave">Cada plano leva alguns minutos na placa. Pode fechar a aba: o trabalho continua,
            e os quadros aparecem abaixo conforme ficam prontos.</p>
            <button type="button" class="botao pequeno perigo" data-cancelar="${esc(trabalho.id)}">Cancelar</button>` : ""}
    </div>`;
}

function cenaHtml(cena) {
    let quadros = "";
    if (cena.video) {
        quadros = `<div class="quadro"><video src="${esc(cena.video)}" muted loop playsinline preload="metadata" data-espiar></video></div>`;
    } else if (cena.quadros.length) {
        quadros = cena.quadros.map((q, i) => `<div class="quadro"><img src="${esc(q)}" alt="Quadro da cena ${cena.numero}">${
            cena.planos?.[i] ? `<span class="plano">${esc(cena.planos[i])}</span>` : ""}</div>`).join("");
    } else {
        quadros = `<div class="quadro apagado">${cena.fundo ? `<img src="${esc(cena.fundo)}" alt="">` : ""}<b>ainda não desenhada</b></div>`;
    }
    return `<article class="cartao cena ${deitada() ? "deitada" : ""}">
        <div class="quadros">${quadros}</div>
        <div>
            <h4>Cena ${cena.numero}${cena.cenario ? ` · ${esc(cena.cenario)}` : ""}</h4>
            <div class="falas">${cena.falas.map((f) => `
                <div class="fala">${avatarHtml(f.avatar, f.nome, f.cor)}
                    <div><b style="color:${esc(f.cor)}">${esc(f.nome)}</b>${esc(f.texto)}</div></div>`).join("")}</div>
            ${cena.acao || cena.visual ? `<p class="visual">${esc(cena.acao || cena.visual)}</p>` : ""}
            ${cena.som ? `<p class="visual"><b>Som:</b> ${esc(cena.som)}</p>` : ""}
        </div>
    </article>`;
}

function videoDoEpisodio(ep) {
    if (ep.resultado?.video) {
        return `<video src="${esc(ep.resultado.video)}" poster="${esc(ep.capa || "")}" controls playsinline preload="metadata"></video>`;
    }
    if (ep.capa) return `<img src="${esc(ep.capa)}" alt="">`;
    return `<span class="vazio-video">${icone("claquete", "54px")}O vídeo aparece aqui<br>depois de produzido.</span>`;
}

/* O tempo que o vídeo deve ter: vem das falas, então um tempo maior pede mais roteiro. */
const TEMPOS = [30, 45, 60, 90, 120, 180, 300];
const LIMITE_VERTICAL = 180; // Shorts
const emMinutos = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

function campoDeTempo(ep, ocupado) {
    const atual = ep.validacao.ok ? Math.round(ep.validacao.video) : 0;
    const opcoes = [...new Set([...TEMPOS, ep.duracao].filter(Boolean))]
        .filter((s) => deitada() || s <= LIMITE_VERTICAL)
        .sort((a, b) => a - b);
    const escrita = trabalhoDe("roteiro", ep.id);
    const escrevendo = escrita && ativo(escrita);
    const falta = ep.validacao.ok && ep.duracao && atual < ep.duracao * 0.9;
    const aviso = escrevendo
        ? `${icone("lapis")}Trabalhando no roteiro…`
        : falta
            ? `O roteiro tem fala para uns ${atual}s. Peça mais falas para chegar a ${emMinutos(ep.duracao)}: o que se vê em cada cena continua igual.`
            : "O vídeo dura o que as falas durarem. Para um vídeo maior, escolha o tempo e peça mais falas.";
    return `<div class="tempo">
        <label>${icone("espera")}Tempo do vídeo
            <select id="duracao" ${ocupado || escrevendo ? "disabled" : ""}>
                <option value="">Como está</option>
                ${opcoes.map((s) => `<option value="${s}" ${s === ep.duracao ? "selected" : ""}>${emMinutos(s)} min</option>`).join("")}
            </select></label>
        <p class="suave">${aviso}</p>
        ${falta && !escrevendo ? `<button type="button" class="botao pequeno principal" data-alongar ${ocupado ? "disabled" : ""}>${icone("centelha")}Escrever mais falas</button>` : ""}
    </div>`;
}

async function mudarDuracao(valor) {
    if (estado.rascunho !== null) await salvarEpisodio(); // o texto digitado não se perde
    estado.episodio = await api(`${base()}/episodios/${estado.episodio.id}/duracao`, {
        method: "PUT", corpo: { duracao: valor },
    });
    pintar();
}

function pintarEpisodio() {
    const ep = estado.episodio;
    const trabalho = trabalhoDe("video", ep.id);
    const produzindo = trabalho && ativo(trabalho);
    const nomes = Object.fromEntries(estado.serie.personagens.map((p) => [p.id, p]));
    const r = ep.resultado;
    const escrita = trabalhoDe("roteiro", ep.id);
    const reescrevendo = escrita && ativo(escrita);
    $("#aba").innerHTML = `
        <button type="button" class="botao pequeno fantasma voltar" data-aba="episodios">${icone("voltar")}Todos os episódios</button>
        <div class="ep-topo ${deitada() ? "deitado" : ""}">
            <div class="ep-video ${r?.video ? "pronto" : ""}">${videoDoEpisodio(ep)}</div>
            <div class="ep-info">
                <span class="sobretitulo">Episódio ${ep.numero}</span>
                <h2>${esc(ep.titulo)}</h2>
                <p class="suave">${esc(ep.resumo)}</p>
                ${r?.a_conferir?.length ? `<p class="suave">${icone("alerta")} Para conferir: ${esc(r.a_conferir
                    .map((p) => `plano ${p.plano} (${p.motivo})`).join(", "))}</p>` : ""}
                ${ep.gancho ? `<p class="gancho">${icone("fio")}Fica no ar: ${esc(ep.gancho)}</p>` : ""}
                ${ep.ideias.length ? `<p class="suave">${icone("ideia")} ${esc(ep.ideias.join(" · "))}</p>` : ""}
                ${ep.evolucao.length ? `<ul class="evolucao">${ep.evolucao.map((e) =>
                    `<li><span style="color:${esc(nomes[e.quem]?.cor)}">${esc(nomes[e.quem]?.nome || e.quem)}</span>${esc(e.texto)}</li>`).join("")}</ul>` : ""}
                ${ep.validacao.ok
                    ? `<p class="suave">${ep.validacao.cenas} cenas · cerca de ${Math.round(ep.validacao.segundos)}s de fala</p>`
                    : `<p class="selo erro" style="border-radius:12px">${esc(ep.validacao.erro)}</p>`}
                ${campoDeTempo(ep, produzindo)}
                <div class="acoes">
                    <button type="button" class="botao principal grande" data-produzir ${produzindo || !ep.validacao.ok ? "disabled" : ""}>
                        ${r?.video ? `${icone("refazer")}Produzir de novo` : `${icone("claquete")}Produzir vídeo`}</button>
                    ${r?.video ? `<a class="botao grande" href="${esc(r.video)}" download="${esc(estado.sid)}-${esc(ep.id)}.mp4">${icone("baixar")}Baixar MP4</a>` : ""}
                    ${ep.validacao.ok && !r?.video ? `<button type="button" class="botao grande" data-melhorar ${produzindo || reescrevendo ? "disabled" : ""}>${icone("centelha")}Deixar mais envolvente</button>` : ""}
                    <button type="button" class="botao grande fantasma" data-editar-roteiro>${icone("lapis")}Editar roteiro</button>
                    <button type="button" class="botao pequeno perigo" data-remover-ep>Remover</button>
                </div>
                ${ep.capa_social !== undefined ? `<div class="acoes capa-do-post">
                    ${ep.capa_social ? `<a class="botao pequeno" href="${esc(ep.capa_social)}" download="${esc(estado.sid)}-${esc(ep.id)}-capa.jpg">${icone("baixar")}Baixar capa</a>` : ""}
                    <button type="button" class="botao pequeno fantasma" data-capa="${ep.capa_social ? "proxima" : "criar"}">${icone("cenario")}${ep.capa_social ? "Trocar imagem da capa" : "Criar capa para postar"}</button>
                </div>` : ""}
                ${r?.video ? `<p class="suave">${Math.round(r.duracao)}s de vídeo · ${r.planos} planos · produzido em ${r.minutos_de_producao} min ·
                    <a href="/editor">abrir no editor</a></p>` : ""}
                <div id="andamento">${cartaoDeAndamento(trabalho)}</div>
            </div>
        </div>
        <section class="secao">
            <div class="secao-topo"><div><h2>Cena a cena</h2><p>Quem fala o quê, e o que a placa já desenhou.</p></div></div>
            <div class="cenas" id="cenas">${ep.cenas.map(cenaHtml).join("")}</div>
            <details class="roteiro" id="roteiro" ${estado.rascunho !== null || !ep.validacao.ok ? "open" : ""}>
                <summary>Roteiro em texto</summary>
                <textarea id="texto" spellcheck="false">${esc(estado.rascunho ?? ep.texto)}</textarea>
                <button type="button" class="botao principal pequeno" data-salvar>Salvar roteiro</button>
                <span class="suave">Ctrl+S salva. Falas no formato <b>NOME: fala</b>.</span>
            </details>
        </section>`;
    const registro = $(".registro");
    if (registro) registro.scrollTop = registro.scrollHeight;
}

async function salvarEpisodio() {
    const texto = $("#texto").value;
    estado.episodio = await api(`${base()}/episodios/${estado.episodio.id}`, { method: "PUT", corpo: { texto } });
    estado.rascunho = null;
    aplicar(await api(base()));
    pintar();
    return estado.episodio;
}

const ideiasMarcadas = () => [...document.querySelectorAll("[data-usar]:checked")].map((c) => c.dataset.usar);

async function novoEpisodio(modo) {
    const corpo = {
        modo, ideia: $("#ideia").value, ideias: ideiasMarcadas(),
        segundos: Number($("#segundos").value) || 45,
    };
    // em branco a IA não roda: a ideia digitada vai para a caixa e não se perde
    if (modo === "branco" && corpo.ideia.trim()) {
        await api(`${base()}/ideias`, { method: "POST", corpo: { texto: corpo.ideia } });
    }
    const dados = await api(`${base()}/episodios`, { method: "POST", corpo });
    estado.ideia = "";
    if (dados.trabalho) {
        avisar("Ideia enviada. O roteiro aparece na galeria quando ficar pronto.");
        await acompanhar();
        pintar();
        return;
    }
    aplicar(dados);
    estado.episodio = null;
    ir(estado.sid, "episodios", dados.id);
}

/* -------------------------------------------------------------- história */

function pintarHistoria() {
    const s = estado.serie;
    const { arco, ideias } = s.historia;
    $("#aba").innerHTML = `<div class="historia">
        <div>
            <div class="cartao bloco">
                <h3>Para onde a história vai</h3>
                <p>O rumo que o roteirista segue em todos os episódios.</p>
                <textarea id="arco" rows="4" placeholder="A barbearia corre o risco de fechar; o Texugo aprende a pedir ajuda.">${esc(arco)}</textarea>
                <button type="button" class="botao pequeno" data-salvar-arco style="margin-top:10px">Salvar rumo</button>
            </div>
            <div class="cartao bloco">
                <h3>Caixa de ideias</h3>
                <p>Anote quando surgir. O próximo episódio encaixa as pendentes na história.</p>
                <div style="display:flex;gap:8px">
                    <input id="nova-ideia" maxlength="400" placeholder="a coruja esconde um segredo">
                    <button type="button" class="botao" data-adicionar-ideia>Guardar</button>
                </div>
                <ul class="ideias">${[...ideias].reverse().map((i) => `
                    <li class="${i.usada_em ? "usada" : ""}"><span>${esc(i.texto)}</span>
                        ${i.usada_em ? `<span class="selo ok" style="flex:none">ep ${numeroDe(i.usada_em)}</span>` : ""}
                        <button type="button" data-apagar-ideia="${esc(i.id)}" aria-label="Apagar ideia">${icone("fechar")}</button></li>`).join("")}</ul>
            </div>
        </div>
        <div>
            <div class="cartao bloco">
                <h3>Linha do tempo</h3>
                <p>O que já aconteceu. É isto que o roteirista lembra.</p>
                ${estado.episodios.length ? `<ol class="linha-tempo">${estado.episodios.map((e) => `
                    <li data-ep="${esc(e.id)}">
                        <span class="mini">${e.capa ? `<img src="${esc(e.capa)}" alt="">` : icone("claquete", "24px")}</span>
                        <span><h4>${e.numero}. ${esc(e.titulo)}</h4><p>${esc(e.resumo || "Sem resumo.")}</p>
                        ${e.gancho ? `<span class="gancho">${icone("fio")}${esc(e.gancho)}</span>` : ""}</span>
                    </li>`).join("")}</ol>` : '<p class="suave">A linha do tempo nasce com o primeiro episódio.</p>'}
            </div>
            <div class="cartao bloco">
                <h3>Como cada um mudou</h3>
                <p>A profundidade dos personagens, episódio a episódio.</p>
                ${s.personagens.map((p) => `
                    <div style="display:flex;gap:12px;margin-bottom:14px">${avatarHtml(p.imagem, p.nome, p.cor)}
                        <div><b style="color:${esc(p.cor)}">${esc(p.nome)}</b>
                        <div class="suave">${esc(p.papel || "Sem jeito definido ainda (edite no Elenco).")}</div>
                        <ul class="evolucao">${p.evolucao.map((e) => `<li><span>ep ${numeroDe(e.episodio)}</span>${esc(e.texto)}</li>`).join("")}</ul></div>
                    </div>`).join("")}
            </div>
        </div>
    </div>`;
}

/* --------------------------------------------------------- elenco e sets */

/** Criar uma voz pela descrição; vale para um personagem ou para o narrador. */
function blocoDeVoz(ident, descricao) {
    if (!estado.criarVoz) return "";
    const trabalho = trabalhoDe("voz", ident);
    const criando = trabalho && ativo(trabalho);
    return `<div class="campos voz-criar">
        <label>Criar uma voz própria: descreva como ela soa
            <textarea name="voz_descricao" rows="2" placeholder="homem de meia-idade, voz grave e rouca, resmungão mas carinhoso, fala devagar">${esc(descricao)}</textarea></label>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
            <button type="button" class="botao pequeno" data-criar-voz="${esc(ident)}" ${criando ? "disabled" : ""}>
                ${icone(criando ? "espera" : "voz")}${criando ? "Criando a voz…" : "Criar voz"}</button>
            <button type="button" class="botao pequeno fantasma" data-ouvir="${esc(ident)}">${icone("play")}Ouvir</button>
        </div>
    </div>`;
}

function pintarElenco() {
    $("#aba").innerHTML = `<div class="elenco">
        ${estado.serie.personagens.map((p) => `
            <article class="cartao clicavel ator" data-editar="${esc(p.id)}">
                ${p.imagem ? `<img src="${esc(p.imagem)}" alt="${esc(p.nome)}">` : '<div class="sem-arte">sem imagem ainda<br>clique para enviar ou gerar</div>'}
                <div class="sobre">
                    <h3><span class="cor" style="background:${esc(p.cor)};color:${esc(p.cor)}"></span>${esc(p.nome)}</h3>
                    <p>${esc(p.papel || p.descricao)}</p>
                    <div class="linha">
                        <button type="button" class="botao pequeno" data-ouvir="${esc(p.id)}">${icone("voz")}${esc(nomeVoz(p.voz).split(" ·")[0])}</button>
                        <button type="button" class="botao pequeno fantasma" data-editar="${esc(p.id)}">Editar</button>
                    </div>
                </div>
            </article>`).join("")}
        <button type="button" class="serie-nova ator" data-editar=""><span>${icone("mais")}Novo personagem</span></button>
    </div>`;
}

function pintarCenarios() {
    const molde = deitada() ? "cenario-h" : "cenario-v";
    $("#aba").innerHTML = `<div class="elenco ${deitada() ? "largo" : ""}">
        ${estado.serie.cenarios.map((c) => `
            <article class="cartao clicavel ator ${molde}" data-editar="${esc(c.id)}">
                ${c.imagem ? `<img src="${esc(c.imagem)}" alt="${esc(c.id)}">` : '<div class="sem-arte">sem imagem ainda<br>clique para enviar ou gerar</div>'}
                <div class="sobre"><h3>${esc(c.id)}</h3><p>${esc(c.descricao)}</p></div>
            </article>`).join("")}
        <button type="button" class="serie-nova ator ${molde}" data-editar=""><span>${icone("mais")}Novo cenário</span></button>
    </div>`;
}

function pintarObjetos() {
    $("#aba").innerHTML = `
        <p class="suave">Coisas que voltam nos episódios e puxam a história. No roteiro, use a linha <code>Objetos:</code>.</p>
        <div class="elenco">
        ${(estado.serie.objetos || []).map((o) => `
            <article class="cartao clicavel ator" data-editar="${esc(o.id)}">
                ${o.imagem ? `<img src="${esc(o.imagem)}" alt="${esc(o.nome)}">` : '<div class="sem-arte">sem imagem ainda<br>clique para enviar ou gerar</div>'}
                <div class="sobre"><h3>${esc(o.nome)}</h3><p>No roteiro: ${esc(o.id)}</p></div>
            </article>`).join("")}
        <button type="button" class="serie-nova ator" data-editar=""><span>${icone("mais")}Novo objeto</span></button>
    </div>`;
}

const opcoesVoz = (atual, comAuto) =>
    (comAuto ? '<option value="">Escolher automaticamente</option>' : "") +
    estado.vozes.map((v) => `<option value="${esc(v.id)}" ${v.id === atual ? "selected" : ""}>${esc(nomeVoz(v.id))}</option>`).join("");

const opcoesSotaque = (atual, herdar) =>
    (herdar ? `<option value="">${esc(herdar)}</option>` : "") +
    estado.sotaques.map((r) => `<option value="${esc(r.id)}" ${r.id === atual ? "selected" : ""}>${esc(r.nome)}</option>`).join("");

/* copiar a voz de uma gravação: é o jeito de ter o sotaque exato de uma pessoa */
function blocoDeGravacao(ident) {
    if (!estado.copiarVoz) return "";
    return `<details class="gravacao"><summary>${icone("voz")}Usar uma gravação (copia o jeito e o sotaque)</summary>
        <p class="suave">10 a 20 segundos de fala limpa, sem música, de alguém da região que você quer.</p>
        <input type="file" data-gravacao accept="audio/*,video/*">
        <label class="marcar"><input type="checkbox" data-autorizo> Quem gravou me autorizou a usar a voz</label>
        <button type="button" class="botao pequeno" data-enviar-voz="${esc(ident)}">Copiar esta voz</button>
    </details>`;
}

async function enviarGravacao(botao) {
    const bloco = botao.closest(".gravacao");
    const arquivo = bloco.querySelector("[data-gravacao]").files[0];
    if (!arquivo) return avisar("Escolha o arquivo com a fala.", true);
    if (!bloco.querySelector("[data-autorizo]").checked) return avisar("Confirme a autorização de quem gravou.", true);
    const ident = botao.dataset.enviarVoz;
    const envio = new FormData();
    envio.append("arquivo", arquivo);
    envio.append("autorizo", "sim");
    botao.disabled = true;
    botao.textContent = "Ouvindo a gravação…";
    try {
        aplicar(await api(`${base()}/voz/${ident}/gravacao`, { method: "POST", formulario: envio }));
        await carregarLista();
        pintar();
        if (ident !== "narrador") abrirItem(ident);
        avisar("Voz copiada. Ouça antes de produzir.");
    } finally {
        botao.disabled = false;
        botao.textContent = "Copiar esta voz";
    }
}

function abrirItem(ident) {
    const personagem = estado.aba === "personagens";
    const objeto = estado.aba === "objetos";
    const colecao = estado.serie[estado.aba];
    const item = colecao.find((x) => x.id === ident) || null;
    const janela = $("#janela");
    janela.dataset.item = item ? item.id : "";
    const titulo = item ? (item.nome || item.id)
        : personagem ? "Novo personagem" : objeto ? "Novo objeto" : "Novo cenário";
    const molde = personagem || objeto ? "" : (deitada() ? "cenario-h" : "cenario-v");

    const campos = personagem ? `
        <label>Nome<input name="nome" required maxlength="40" value="${esc(item?.nome)}"></label>
        <label>Aparência (pode escrever em português; diga qual é o bicho)
            <textarea name="descricao" rows="3" required placeholder="um jabuti carteiro, com boné azul e bolsa de couro">${esc(item?.descricao)}</textarea></label>
        <label>Jeito de ser e de falar (o roteirista lê isto)
            <textarea name="papel" rows="2" placeholder="resmungão, mas de bom coração; fala frases curtas">${esc(item?.papel)}</textarea></label>
        <div class="dupla">
            <label>Voz<select name="voz">${opcoesVoz(item?.voz || "", !item)}</select></label>
            ${item
                ? `<label>Cor da legenda<input type="color" name="cor" value="${esc(item.cor)}"></label>`
                : `<label>Gênero da voz<select name="genero"><option value="">Tanto faz</option><option value="f">Feminina</option><option value="m">Masculina</option></select></label>`}
        </div>
        <label>Sotaque (vale para o roteiro e para vozes criadas pela descrição)
            <select name="sotaque">${opcoesSotaque(item?.sotaque || "", "Igual ao da série")}</select></label>
        ${item ? blocoDeVoz(item.id, item.voz_descricao) : ""}
        ${item ? blocoDeGravacao(item.id) : ""}
        ${item ? `<div class="dupla">
            <label>Tom (semitons): <output>${item.tom}</output>
                <input type="range" name="tom" min="-8" max="8" step="0.5" value="${item.tom}"></label>
            <label>Ritmo: <output>${item.ritmo}</output>
                <input type="range" name="ritmo" min="0.7" max="1.4" step="0.05" value="${item.ritmo}"></label>
        </div>` : ""}` : objeto ? `
        <label>Nome<input name="nome" required maxlength="40" value="${esc(item?.nome)}"></label>
        <label>Como é o objeto (pode escrever em português)
            <textarea name="descricao" rows="4" required placeholder="uma tesoura dourada antiga, com uma fita vermelha no cabo">${esc(item?.descricao)}</textarea></label>` : `
        <label>Nome do lugar<input name="nome" required maxlength="40" value="${esc(item?.id)}" ${item ? "readonly" : ""}></label>
        <label>Como é o lugar (só o lugar, sem citar gente)
            <textarea name="descricao" rows="4" required placeholder="uma barbearia antiga e aconchegante, com cadeira de couro vermelho e luz da manhã">${esc(item?.descricao)}</textarea></label>
        <label>Som do lugar (barulho de fundo, bem leve; vazio: o app deduz do lugar)
            <input name="ambiente" maxlength="200" value="${esc(item?.ambiente)}" placeholder="barbearia calma, rua ao longe"></label>
        <label>Música no rádio (vazio: sem rádio em cena)
            <input name="radio" maxlength="200" value="${esc(item?.radio)}" placeholder="bossa nova instrumental, violão suave"></label>
        ${item && item.radio && item.imagem && !item.radio_na_arte
            ? `<button type="button" class="botao pequeno" data-gerar="radio">${icone("centelha")}Colocar o rádio na imagem</button>` : ""}`;

    janela.innerHTML = `
        <h2>${esc(titulo)}</h2>
        <form class="janela-duas" method="dialog">
            <div class="campos">
                <div class="moldura ${molde}">${item?.imagem ? `<img src="${esc(item.imagem)}" alt="">` : "sem imagem ainda"}</div>
                <label>Enviar a minha arte (PNG, JPG ou WEBP)<input type="file" name="arte" accept="image/png,image/jpeg,image/webp"></label>
                ${item ? `<div style="display:flex;gap:8px;flex-wrap:wrap">
                    <button type="button" class="botao pequeno" data-gerar="novo">${icone("centelha")}${item.imagem ? "Gerar outra" : "Gerar pela descrição"}</button>
                    ${personagem && item.original ? '<button type="button" class="botao pequeno" data-gerar="padronizar">Padronizar minha arte</button>' : ""}
                    ${item.original ? '<button type="button" class="botao pequeno fantasma" data-original>Usar a original</button>' : ""}
                </div>` : '<p class="suave">Sem arte enviada, a imagem é desenhada pela descrição na primeira produção.</p>'}
            </div>
            <div class="campos">${campos}
                ${item && personagem && item.evolucao.length ? `<div><b class="suave">Como mudou</b>
                    <ul class="evolucao">${item.evolucao.map((e) => `<li><span>ep ${numeroDe(e.episodio)}</span>${esc(e.texto)}</li>`).join("")}</ul></div>` : ""}
                <div class="rodape">
                    ${item ? '<button type="button" class="botao pequeno perigo esquerda" data-remover>Remover</button>' : ""}
                    <button type="button" class="botao pequeno fantasma" data-fechar>Fechar</button>
                    <button type="submit" class="botao pequeno principal">Salvar</button>
                </div>
            </div>
        </form>`;
    if (!janela.open) janela.showModal();
}

async function salvarItem(formulario) {
    const janela = $("#janela");
    const colecao = estado.aba;
    const corpo = {};
    let arquivo = null;
    for (const [chave, valor] of new FormData(formulario)) {
        if (chave === "arte") arquivo = valor.size ? valor : null;
        else corpo[chave] = valor;
    }
    let ident = janela.dataset.item;
    if (ident) {
        aplicar(await api(`${base()}/${colecao}/${ident}`, { method: "PUT", corpo }));
    } else {
        const dados = await api(`${base()}/${colecao}`, { method: "POST", corpo });
        ident = dados.id;
        aplicar(dados);
    }
    if (arquivo) {
        const envio = new FormData();
        envio.append("arquivo", arquivo);
        aplicar(await api(`${base()}/${colecao}/${ident}/arte`, { method: "POST", formulario: envio }));
    }
    await carregarLista();
    pintar();
    abrirItem(ident);
    avisar("Salvo.");
}

/* --------------------------------------------------------------- ajustes */

function pintarAjustes() {
    const s = estado.serie;
    const pronto = estado.estilos.find((e) => e.texto === s.estilo);
    $("#aba").innerHTML = `<form class="cartao bloco campos" style="max-width:720px" data-ajustes>
        <label>Nome da série<input name="nome" value="${esc(s.nome)}" maxlength="60"></label>
        <label>Premissa<textarea name="premissa" rows="3">${esc(s.premissa)}</textarea></label>
        <div class="dupla">
            <label>Formato<select name="formato">${estado.formatos.map((f) =>
                `<option value="${esc(f)}" ${f === s.formato ? "selected" : ""}>${esc(NOMES_FORMATO[f] || f)}</option>`).join("")}</select></label>
            <label>Estilo visual<select name="estilo_pronto">
                ${estado.estilos.map((e) => `<option value="${esc(e.id)}" ${pronto?.id === e.id ? "selected" : ""}>${esc(e.nome)}</option>`).join("")}
                <option value="" ${pronto ? "" : "selected"}>Meu próprio texto</option></select></label>
        </div>
        <label>Meu próprio estilo (inglês; vale quando o menu está em "Meu próprio texto")
            <input name="estilo_livre" value="${esc(pronto ? "" : s.estilo)}"></label>
        <label>Estrutura de todo episódio (um passo por linha)
            <textarea name="estrutura" rows="6">${esc(s.estrutura.join("\n"))}</textarea></label>
        <div class="dupla">
            <label>Sotaque da série<select name="sotaque">${opcoesSotaque(s.sotaque || "neutro")}</select></label>
            <label>Sotaque do narrador<select name="sotaque_narrador">${opcoesSotaque(s.narrador.sotaque || "", "Igual ao da série")}</select></label>
        </div>
        <div class="dupla">
            <label>Voz do narrador<select name="voz">${opcoesVoz(s.narrador.voz, false)}</select></label>
            <label>Cor da legenda do narrador<input type="color" name="cor" value="${esc(s.narrador.cor)}"></label>
        </div>
        ${blocoDeVoz("narrador", s.narrador.voz_descricao)}
        ${blocoDeGravacao("narrador")}
        <div style="display:flex;gap:10px;flex-wrap:wrap">
            <button type="submit" class="botao principal">Salvar</button>
            ${estado.criarVoz ? "" : `<button type="button" class="botao fantasma" data-ouvir="narrador">${icone("voz")}Ouvir narrador</button>`}
            <button type="button" class="botao perigo" data-remover-serie>Mover série para a lixeira</button>
        </div>
        <p class="suave">Arquivos desta série: ${esc(s.pasta)}. Mudar estilo ou formato não redesenha o que já existe;
            use "Gerar outra" em cada personagem e cenário.</p>
    </form>`;
}

async function salvarAjustes(formulario) {
    const f = Object.fromEntries(new FormData(formulario));
    const corpo = {
        nome: f.nome, premissa: f.premissa, formato: f.formato,
        estilo: f.estilo_pronto || f.estilo_livre,
        estrutura: f.estrutura.split("\n"),
        sotaque: f.sotaque,
        narrador: { voz: f.voz, cor: f.cor, sotaque: f.sotaque_narrador },
    };
    aplicar(await api(base(), { method: "PATCH", corpo }));
    await carregarLista();
    pintar();
    avisar("Ajustes salvos.");
}

function abrirNova() {
    const janela = $("#janela");
    if (janela.open) return;
    janela.dataset.item = "";
    janela.innerHTML = `<h2>Nova série</h2>
        <form class="campos" method="dialog" data-nova>
            <label>Nome<input name="nome" required maxlength="60" placeholder="Barbearia do Texugo"></label>
            <label>Premissa<textarea name="premissa" rows="3" placeholder="Um texugo barbeiro atende os bichos do bairro e sempre se mete em confusão."></textarea></label>
            <div class="dupla">
                <label>Formato<select name="formato">${estado.formatos.map((f) => `<option value="${esc(f)}">${esc(NOMES_FORMATO[f] || f)}</option>`).join("")}</select></label>
                <label>Estilo<select name="estilo">${estado.estilos.map((e) => `<option value="${esc(e.id)}">${esc(e.nome)}</option>`).join("")}</select></label>
            </div>
            <label>Voz do narrador<select name="narrador">${opcoesVoz("piper:pt_BR-faber-medium", false)}</select></label>
            <div class="rodape">
                <button type="button" class="botao pequeno fantasma" data-fechar>Cancelar</button>
                <button type="submit" class="botao pequeno principal">Criar série</button>
            </div>
        </form>`;
    janela.showModal();
}

/* ------------------------------------------------------------------ fila */

let relogio = null;

function pintarStatus() {
    const rodando = estado.trabalhos.find((t) => t.status === "rodando")
        || estado.trabalhos.find((t) => t.status === "na fila");
    const caixa = $("#nav-status");
    if (rodando) {
        caixa.innerHTML = `<span class="ponto trabalhando"></span><span class="texto">${esc(rodando.serie)}: ${esc(rodando.progresso.at(-1) || rodando.status)}</span>`;
    } else if (estado.gerador) {
        caixa.innerHTML = estado.gerador.instalado
            ? '<span class="ponto"></span><span class="texto">Gerador de vídeo pronto neste PC</span>'
            : `<span class="ponto falta"></span><span class="texto">Gerador de vídeo não encontrado em ${esc(estado.gerador.pasta)}</span>`;
    }
}

/** Atualiza só o andamento e as cenas: o texto que você está editando não é tocado. */
async function atualizarProducao() {
    const ep = estado.episodio;
    if (!ep || !$("#andamento")) return;
    const trabalho = trabalhoDe("video", ep.id);
    // só redesenha quando muda: trocar o botão a cada 2 s engolia o clique em Cancelar
    const alvo = $("#andamento");
    const cartao = cartaoDeAndamento(trabalho);
    if (alvo.cartao !== cartao) {
        alvo.innerHTML = cartao;
        alvo.cartao = cartao;
        const registro = $(".registro");
        if (registro) registro.scrollTop = registro.scrollHeight;
    }
    if (trabalho?.status === "rodando" && estado.voltas % 5 === 0) {
        const novo = await api(`${base()}/episodios/${ep.id}`);
        const cenas = $("#cenas");
        const desenhos = (lista) => JSON.stringify(lista.map((c) => [c.quadros, c.video]));
        if (cenas && estado.episodio?.id === novo.id && desenhos(novo.cenas) !== desenhos(ep.cenas)) {
            estado.episodio = novo;
            cenas.innerHTML = novo.cenas.map(cenaHtml).join("");
        }
    }
}

async function acompanhar() {
    clearTimeout(relogio);
    const dados = await api("/api/series/trabalhos").catch(() => null);
    if (!dados) {
        relogio = setTimeout(acompanhar, 5000);
        return;
    }
    estado.trabalhos = dados.trabalhos;
    estado.voltas += 1;
    let terminou = null;
    for (const t of estado.trabalhos) {
        if (ativo(t)) {
            estado.vistos.add(t.id);
        } else if (estado.vistos.delete(t.id)) {
            terminou = t;
            if (t.status === "erro") avisar(t.erro, "erro");
            else if (t.status === "pronto") avisar({ arte: "Imagem pronta.", roteiro: "Roteiro pronto!", video: "Seu episódio está pronto!", voz: "Voz criada! Clique em Ouvir." }[t.tipo]);
        }
    }
    pintarStatus();
    if (terminou) {
        await recarregar();
        if (terminou.serie === estado.sid) {
            const janela = $("#janela");
            if (terminou.tipo === "roteiro" && terminou.resultado) {
                ir(estado.sid, "episodios", terminou.resultado.episodio);
            } else if ((terminou.tipo === "arte" || terminou.tipo === "voz") && janela.open && janela.dataset.item) {
                abrirItem(janela.dataset.item);
            }
        }
    } else {
        await atualizarProducao().catch(() => {});
    }
    if (estado.trabalhos.some(ativo)) relogio = setTimeout(acompanhar, 2000);
}

/* --------------------------------------------------------------- eventos */

async function ouvir(ident) {
    const dados = await api(`${base()}/voz/${ident}`, { method: "POST", corpo: {} });
    await new Audio(dados.url).play();
}

async function criarVoz(ident, botao) {
    const caixa = botao.closest(".voz-criar");
    const descricao = caixa.querySelector("textarea").value;
    const genero = botao.closest("form")?.querySelector('[name="genero"]')?.value || "";
    await api(`${base()}/voz/${ident}/criar`, { method: "POST", corpo: { descricao, genero } });
    botao.disabled = true;
    botao.innerHTML = `${icone("espera")}Criando a voz…`;
    avisar("Criando a voz na sua placa…");
    await acompanhar();
}

async function guardarIdeia(texto) {
    if (!texto.trim()) return avisar("Escreva a ideia primeiro.", "erro");
    aplicar(await api(`${base()}/ideias`, { method: "POST", corpo: { texto } }));
    estado.ideia = "";
    pintar();
    avisar("Ideia guardada na caixa.");
}

async function aoClicar(evento) {
    const alvo = evento.target.closest("button, [data-editar], [data-ep]");
    if (!alvo) return;
    const janela = $("#janela");
    const dados = alvo.dataset;
    if (alvo.id === "nova-serie" || alvo.hasAttribute("data-nova-serie")) abrirNova();
    else if (dados.serie) ir(dados.serie);
    else if (dados.aba) ir(estado.sid, dados.aba);
    else if (dados.editar !== undefined) abrirItem(dados.editar);
    else if (dados.ouvir) await ouvir(dados.ouvir);
    else if (dados.criarVoz) await criarVoz(dados.criarVoz, alvo);
    else if (dados.enviarVoz) await enviarGravacao(alvo);
    else if (alvo.hasAttribute("data-fechar")) janela.close();
    else if (dados.gerar) {
        await api(`${base()}/${estado.aba}/${janela.dataset.item}/gerar`, { method: "POST", corpo: { modo: dados.gerar } });
        avisar("Desenhando na sua placa… a imagem aparece aqui.");
        await acompanhar();
    } else if (dados.capa) {
        const ep = estado.episodio;
        const feita = await api(`${base()}/episodios/${ep.id}/capa`, { method: "POST", corpo: { proxima: dados.capa === "proxima" } });
        ep.capa_social = ep.capa = feita.capa_social;
        await recarregar();
        avisar("Capa pronta.");
    } else if (alvo.hasAttribute("data-original")) {
        aplicar(await api(`${base()}/${estado.aba}/${janela.dataset.item}/original`, { method: "POST" }));
        pintar();
        abrirItem(janela.dataset.item);
    } else if (alvo.hasAttribute("data-remover")) {
        if (!confirm("Remover da série? A pasta vai para a lixeira da série.")) return;
        aplicar(await api(`${base()}/${estado.aba}/${janela.dataset.item}`, { method: "DELETE" }));
        janela.close();
        await carregarLista();
        pintar();
    } else if (alvo.hasAttribute("data-proximo")) {
        ir(estado.sid, "episodios");
        setTimeout(() => { $("#proximo")?.scrollIntoView({ block: "center" }); $("#ideia")?.focus(); }, 80);
    } else if (dados.assistir) {
        const ep = estado.episodios.find((e) => e.id === dados.assistir);
        tocar(ep.resultado.video, ep.titulo);
    } else if (dados.ep) ir(estado.sid, "episodios", dados.ep);
    else if (dados.novo) await novoEpisodio(dados.novo);
    else if (alvo.hasAttribute("data-guardar-ideia")) await guardarIdeia($("#ideia").value);
    else if (alvo.hasAttribute("data-adicionar-ideia")) await guardarIdeia($("#nova-ideia").value);
    else if (dados.apagarIdeia) {
        aplicar(await api(`${base()}/ideias/${dados.apagarIdeia}`, { method: "DELETE" }));
        pintar();
    } else if (alvo.hasAttribute("data-salvar-arco")) {
        aplicar(await api(base(), { method: "PATCH", corpo: { arco: $("#arco").value } }));
        pintar();
        avisar("Rumo da história salvo.");
    } else if (alvo.hasAttribute("data-editar-roteiro")) {
        $("#roteiro").open = true;
        $("#roteiro").scrollIntoView();
    } else if (alvo.hasAttribute("data-salvar")) {
        await salvarEpisodio();
        avisar("Roteiro salvo.");
    } else if (alvo.hasAttribute("data-melhorar")) {
        const ep = await salvarEpisodio();
        if (!ep.validacao.ok) return;
        await api(`${base()}/episodios/${ep.id}/melhorar`, { method: "POST" });
        await acompanhar();
        pintar();
    } else if (alvo.hasAttribute("data-alongar")) {
        const ep = await salvarEpisodio();
        if (!ep.validacao.ok) return;
        await api(`${base()}/episodios/${ep.id}/alongar`, { method: "POST" });
        await acompanhar();
        pintar();
    } else if (alvo.hasAttribute("data-produzir")) {
        const ep = await salvarEpisodio();
        if (!ep.validacao.ok) return;
        await api(`${base()}/episodios/${ep.id}/produzir`, { method: "POST" });
        await acompanhar();
        pintar();
    } else if (alvo.hasAttribute("data-produzir-todos")) {
        if (!confirm("Pôr na fila todos os episódios sem vídeo? São horas de placa: deixe o computador ligado.")) return;
        await api(`${base()}/produzir-todos`, { method: "POST" });
        await acompanhar();
        pintar();
    } else if (alvo.hasAttribute("data-remover-ep")) {
        if (!confirm("Remover este episódio? O roteiro vai para a lixeira da série.")) return;
        aplicar(await api(`${base()}/episodios/${estado.episodio.id}`, { method: "DELETE" }));
        estado.episodio = null;
        estado.rascunho = null;
        await carregarLista();
        ir(estado.sid, "episodios");
    } else if (alvo.hasAttribute("data-remover-serie")) {
        if (!confirm(`Mover "${estado.serie.nome}" inteira para a lixeira (series/.lixeira)?`)) return;
        await api(base(), { method: "DELETE" });
        Object.assign(estado, { sid: "", serie: null, episodios: [], episodio: null });
        await carregarLista();
        ir();
    } else if (dados.cancelar) {
        await api(`/api/series/trabalhos/${dados.cancelar}`, { method: "DELETE" });
        await acompanhar();
        pintar();
    }
}

async function aoEnviar(evento) {
    evento.preventDefault();
    const formulario = evento.target;
    const botao = evento.submitter;
    if (botao) botao.disabled = true;
    try {
        if (formulario.hasAttribute("data-nova")) {
            const dados = await api("/api/series", { method: "POST", corpo: Object.fromEntries(new FormData(formulario)) });
            $("#janela").close();
            await carregarLista();
            ir(dados.serie.id, "personagens");
        } else if (formulario.hasAttribute("data-ajustes")) {
            await salvarAjustes(formulario);
        } else {
            await salvarItem(formulario);
        }
    } finally {
        if (botao) botao.disabled = false;
    }
}

document.addEventListener("click", (e) => aoClicar(e).catch(falhou));
document.addEventListener("submit", (e) => aoEnviar(e).catch(falhou));
document.addEventListener("change", (e) => {
    if (e.target.id === "duracao") mudarDuracao(e.target.value).catch(falhou);
});
document.addEventListener("input", (e) => {
    if (e.target.id === "texto") estado.rascunho = e.target.value;
    if (e.target.id === "ideia") estado.ideia = e.target.value;
    if (e.target.type === "range") e.target.closest("label").querySelector("output").value = e.target.value;
});
document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "s" && $("#texto")) {
        e.preventDefault();
        salvarEpisodio().then(() => avisar("Roteiro salvo.")).catch(falhou);
    }
    if (e.key === "Enter" && e.target.id === "nova-ideia") guardarIdeia(e.target.value).catch(falhou);
});
// espiar: a cena ou o pôster toca sozinho quando o mouse passa
document.addEventListener("mouseover", (e) => {
    const video = e.target.closest(".quadro")?.querySelector("video[data-espiar]");
    if (video?.paused) video.play().catch(() => {});
    const poster = e.target.closest("[data-previa]");
    if (poster && !poster.querySelector("video")) {
        const previa = document.createElement("video");
        Object.assign(previa, { src: poster.dataset.previa, muted: true, loop: true, autoplay: true, playsInline: true });
        poster.insertBefore(previa, poster.querySelector(".marca-estado"));
        poster.addEventListener("mouseleave", () => previa.remove(), { once: true });
    }
});
window.addEventListener("hashchange", () => rotear().catch(falhou));
window.addEventListener("beforeunload", (e) => {
    if (estado.rascunho !== null) e.preventDefault();
});

(async () => {
    await carregarLista();
    await rotear();
    await acompanhar();
    if (estado.serie) pintar();
})().catch(falhou);
