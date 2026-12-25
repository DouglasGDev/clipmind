/* Tela inicial: o que existe de verdade no estúdio, em destaque. */
"use strict";

function palco(series, videos) {
    const elenco = series.flatMap((s) => s.elenco).filter((p) => p.imagem).slice(0, 4);
    const video = videos[0];
    const voando = elenco.map((p) =>
        `<figure class="voando" style="margin:0"><img src="${esc(p.imagem)}" alt=""><b style="color:${esc(p.cor)}">${esc(p.nome)}</b></figure>`).join("");
    let centro = "";
    if (video) {
        centro = `<div class="telefone ${video.formato === "horizontal" ? "deitado" : ""}">
            <video src="${esc(video.resultado.video)}" poster="${esc(video.capa || "")}" autoplay muted loop playsinline></video></div>`;
    } else if (series[0]?.fundo) {
        centro = `<div class="telefone"><img src="${esc(series[0].fundo)}" alt=""></div>`;
    } else {
        centro = `<div class="telefone"><div class="sem-video">${icone("claquete", "96px")}</div></div>`;
    }
    $("#palco").innerHTML = voando + centro + `<div class="brilhos">${"<i></i>".repeat(6)}</div>`;
}

function pintar(dados) {
    const { series, videos } = dados;
    const ultima = series[0];
    $("#heroi-acoes").innerHTML = ultima
        ? `<a class="botao principal grande" href="/series#${esc(ultima.id)}/episodios">${icone("play")}Continuar ${esc(ultima.nome)}</a>
           <a class="botao grande" href="/series#nova">${icone("mais")}Nova série</a>`
        : `<a class="botao principal grande" href="/series#nova">${icone("centelha")}Criar minha primeira série</a>`;

    const episodios = series.reduce((n, s) => n + s.episodios, 0);
    const personagens = series.reduce((n, s) => n + s.personagens, 0);
    $("#numeros").innerHTML = [
        [series.length, series.length === 1 ? "série" : "séries"], [personagens, personagens === 1 ? "personagem" : "personagens"],
        [episodios, episodios === 1 ? "episódio" : "episódios"], [dados.vozes, dados.vozes === 1 ? "voz" : "vozes"],
    ].map(([n, rotulo]) => `<div><b>${n}</b><small>${rotulo}</small></div>`).join("");

    palco(series, videos);

    $("#secao-videos").hidden = !videos.length;
    $("#videos").innerHTML = videos.map((v, i) => `
        <button type="button" class="poster" data-video="${i}">
            ${v.capa ? `<img src="${esc(v.capa)}" alt="">` : ""}
            <span class="tocar">${icone("play")}</span>
            <span class="legenda"><small>${esc(v.serie_nome)} · ep ${v.numero}</small><b>${esc(v.titulo)}</b></span>
        </button>`).join("");

    $("#series").innerHTML = series.map((s) => `
        <article class="cartao clicavel serie-cartao" data-abrir="${esc(s.id)}">
            ${s.fundo || s.capa ? `<img class="fundo" src="${esc(s.fundo || s.capa)}" alt="">` : ""}
            <h3>${esc(s.nome)}</h3>
            <p>${esc(s.premissa || "Sem premissa ainda.")}</p>
            <div class="linha">
                <div class="avatares">${s.elenco.slice(0, 5).map((p) =>
                    `<span style="border-color:${esc(p.cor)}" title="${esc(p.nome)}">${p.imagem ? `<img src="${esc(p.imagem)}" alt="">` : esc(p.nome[0])}</span>`).join("")}</div>
                <span class="selo">${s.episodios} episódio(s)${s.ideias_pendentes ? ` · ${icone("ideia")} ${s.ideias_pendentes}` : ""}</span>
                <a class="botao principal pequeno" href="/series#${esc(s.id)}/episodios">Próximo episódio</a>
            </div>
        </article>`).join("") +
        `<a class="serie-nova" href="/series#nova" style="display:grid;place-items:center;text-decoration:none"><span>${icone("mais")}Nova série</span></a>`;

    const status = $("#nav-status");
    if (dados.trabalho) {
        status.innerHTML = `<span class="ponto trabalhando"></span><span class="texto">Produzindo: ${esc(dados.trabalho.progresso.at(-1) || dados.trabalho.serie)}</span>`;
    } else {
        status.innerHTML = dados.gerador
            ? '<span class="ponto"></span><span class="texto">Gerador de vídeo pronto neste PC</span>'
            : '<span class="ponto falta"></span><span class="texto">Gerador de vídeo não instalado</span>';
    }

    for (const botao of document.querySelectorAll("[data-video]")) {
        const video = videos[Number(botao.dataset.video)];
        botao.addEventListener("click", () => tocar(video.resultado.video, video.titulo));
        botao.addEventListener("mouseenter", () => {
            const previa = document.createElement("video");
            Object.assign(previa, { src: video.resultado.video, muted: true, loop: true, autoplay: true, playsInline: true });
            botao.insertBefore(previa, botao.querySelector(".tocar"));
        });
        botao.addEventListener("mouseleave", () => botao.querySelector("video")?.remove());
    }
}

document.addEventListener("click", (evento) => {
    if (evento.target.closest("a, button")) return;
    const cartao = evento.target.closest("[data-abrir]");
    if (cartao) location.href = `/series#${cartao.dataset.abrir}/episodios`;
});

api("/api/inicio").then(pintar).catch(falhou);
