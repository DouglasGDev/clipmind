/* Ícones próprios do estúdio, desenhados em SVG e animados pelo studio.css. */
"use strict";

const TRACOS = {
    claquete: `<rect x="3" y="10" width="18" height="11" rx="2.5"/>
        <g class="a-bate"><path d="M3 10V6.6A1.6 1.6 0 0 1 4.6 5h14.8A1.6 1.6 0 0 1 21 6.6V10Z"/><path d="m7 5 3 5M12.5 5l3 5"/></g>
        <path class="a-pulsa cheio" d="m10 13.5 5 2.8-5 2.8z"/>`,
    centelha: `<path class="a-pisca cheio" d="M11 3c.6 4.4 2.6 6.4 7 7-4.4.6-6.4 2.6-7 7-.6-4.4-2.6-6.4-7-7 4.4-.6 6.4-2.6 7-7Z"/>
        <path class="a-pisca t2 cheio" d="M18.5 15c.25 1.7 1 2.45 2.7 2.7-1.7.25-2.45 1-2.7 2.7-.25-1.7-1-2.45-2.7-2.7 1.7-.25 2.45-1 2.7-2.7Z"/>
        <path class="a-pisca t3 cheio" d="M19.5 2c.2 1.4.8 2 2.2 2.2-1.4.2-2 .8-2.2 2.2-.2-1.4-.8-2-2.2-2.2 1.4-.2 2-.8 2.2-2.2Z"/>`,
    elenco: `<g class="a-balanca"><path d="M2.5 4h10v6a5 5 0 0 1-10 0Z"/><path d="M5.5 7.5h.01M9.5 7.5h.01M5.3 10.6c1.3 1.5 3.1 1.5 4.4 0"/></g>
        <g class="a-balanca t2"><path d="M15 9h6.5v6a5 5 0 0 1-9.4 2.4"/><path d="M15.8 12.3h.01M19 12.3h.01M15.6 17.2c.9-1.1 2.5-1.1 3.4 0"/></g>`,
    ideia: `<path d="M12 4a6 6 0 0 0-3.6 10.8c.5.4.8 1 .8 1.7v.5h5.6v-.5c0-.7.3-1.3.8-1.7A6 6 0 0 0 12 4ZM9.8 20.5h4.4"/>
        <path class="a-pulsa" d="M2.5 10H4M20 10h1.5M4.6 3.9l1.1 1.1M19.4 3.9 18.3 5M12 .8v1"/>`,
    historia: `<path d="M12 6.5C10 5 7 4.500 3 5v13.5c4-.5 7 0 9 1.5 2-1.500 5-2 9-1.500V5c-4-.500-7 0-9 1.500ZM12 6.500V20"/>
        <path class="a-folha" d="M12 6.500c1.8-1.4 4.2-1.900 6.500-1.800v11.800c-2.3-.1-4.7.4-6.500 1.800Z"/>`,
    cenario: `<rect x="3" y="4" width="18" height="16" rx="3"/><path d="m3 17 5-5 4.5 4.5 3-3L21 19"/>
        <circle class="a-pulsa cheio" cx="16" cy="9" r="1.9"/>`,
    objeto: `<path d="M4 11h16v9H4ZM3 8h18v3H3ZM12 8v12"/>
        <path class="a-balanca" d="M12 8C10.5 3.8 6 3.6 6.8 6.2 7.3 8 12 8 12 8s4.7 0 5.2-1.8C18 3.6 13.500 3.8 12 8Z"/>`,
    ajustes: `<path d="M4 7h16M4 12h16M4 17h16"/><circle class="a-desliza no" cx="9" cy="7" r="2.3"/>
        <circle class="a-desliza t2 no" cx="15" cy="12" r="2.3"/><circle class="a-desliza t3 no" cx="8" cy="17" r="2.3"/>`,
    play: `<path class="cheio" d="M8 5.5v13l11-6.5z"/>`,
    voz: `<path class="a-barra" d="M4 10v4"/><path class="a-barra t2" d="M8 7v10"/><path class="a-barra t3" d="M12 4v16"/>
        <path class="a-barra t4" d="M16 7.5v9"/><path class="a-barra t2" d="M20 10v4"/>`,
    fio: `<path class="a-traca" d="M3 15c3-7 6-7 8-3s4.5 5 6.5 1.5S20 8 21 8"/><circle class="a-pisca cheio" cx="21" cy="8" r="1.6"/>`,
    lapis: `<g class="a-escreve"><path d="m4 20 1.2-4.4L16.6 4.2a2 2 0 0 1 2.8 0l.4.4a2 2 0 0 1 0 2.8L8.4 18.8ZM14.5 6.3l3.2 3.2"/></g>
        <path class="a-traca" d="M11 20.5h9"/>`,
    refazer: `<g class="a-gira-hover"><path d="M20 12a8 8 0 1 1-2.4-5.7M19.5 3v4.500H15"/></g>`,
    baixar: `<path class="a-desce" d="M12 4v11m-4.5-4.500L12 15l4.500-4.500"/><path d="M5 20h14"/>`,
    editor: `<g stroke-width="3"><path class="a-desliza" d="M3 6h10m4 0h3"/><path class="a-desliza t2" d="M4 12h4m4 0h8"/><path class="a-desliza t3" d="M3 18h11m4 0h2"/></g>`,
    raio: `<path class="a-brilha" d="M13 2.5 4.500 13.500H11L10 21.500l9.500-12H13Z"/>`,
    tesoura: `<circle cx="6" cy="7" r="2.7"/><circle cx="6" cy="17" r="2.7"/><path class="a-corta" d="M8.3 8.5 20.5 17"/><path class="a-corta t2" d="M8.3 15.500 20.500 7"/>`,
    certo: `<circle cx="12" cy="12" r="9"/><path class="a-traca" d="m8 12.500 2.7 2.700 5.800-5.700"/>`,
    alerta: `<path d="M12 4 2.8 20h18.4ZM12 10v4.500"/><path class="a-pulsa" d="M12 17.400h.01"/>`,
    espera: `<path class="a-roda" d="M12 3a9 9 0 1 1-9 9"/>`,
    mais: `<path d="M12 5v14M5 12h14"/>`,
    voltar: `<path d="m14 6-6 6 6 6"/>`,
    fechar: `<path d="M6 6l12 12M18 6 6 18"/>`,
    lupa: `<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/><path class="a-pisca" d="M9 8.5a3 3 0 0 1 3-.5"/>`,
    mudo: `<path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4Z"/><path class="a-pisca" d="m16 9.5 5 5m0-5-5 5"/>`,
    volume: `<path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4Z"/><path class="a-pulsa" d="M15.5 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11"/>`,
    elo: `<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1.5 1.5M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1.5-1.5"/>`,
    celular: `<rect x="6.5" y="2.5" width="11" height="19" rx="3"/><path class="a-pulsa cheio" d="m10 9 5 3-5 3z"/>`,
    comprimir: `<path class="a-desce" d="M12 2.5v6m-3-3 3 3 3-3"/><path d="M5 12h14"/><path d="M12 21.5v-6m-3 3 3-3 3 3"/>`,
    musica: `<g class="a-balanca"><path d="M9 18V6l10-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="16.5" cy="16" r="2.5"/></g>`,
    velocidade: `<path class="a-desliza cheio" d="M3 6.5v11l8-5.5zM12 6.5v11l8-5.5z"/>`,
    fade: `<circle cx="12" cy="12" r="9"/><path class="a-pulsa cheio" d="M12 3a9 9 0 0 1 0 18Z"/>`,
    recorte: `<path d="M6 2v16h16M2 6h16v16"/>`,
    texto: `<path d="M5 7V4.5h14V7M12 4.5v15M9 19.5h6"/>`,
    balao: `<path d="M4 5h16v11H10l-5 4v-4H4Z"/><path class="a-pisca" d="M8.5 10.5h.01"/><path class="a-pisca t2" d="M12 10.5h.01"/><path class="a-pisca t3" d="M15.5 10.5h.01"/>`,
    arquivo: `<path d="M6 3h8l4 4v14H6ZM14 3v4h4"/>`,
    grade: `<rect x="3.5" y="3.5" width="7" height="7" rx="1.5"/><rect class="a-pulsa" x="13.5" y="3.5" width="7" height="7" rx="1.5"/><rect class="a-pulsa t2" x="3.5" y="13.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.5"/>`,
};

/* o desenho de cada ferramenta de vídeo (o servidor manda o nome) */
const ICONE_DA_FERRAMENTA = {
    inspect_video: "lupa", detect_scenes: "claquete", cut_video: "tesoura", cut_multiple_segments: "editor",
    remove_silence: "mudo", join_videos: "elo", optimize_for_youtube: "raio", resize_for_shorts: "celular",
    compress_video: "comprimir", convert_video: "refazer", create_thumbnail: "cenario", create_contact_sheet: "grade",
    create_gif: "claquete", extract_audio: "musica", normalize_audio: "volume", add_music: "musica",
    change_speed: "velocidade", fade_video: "fade", rotate_video: "refazer", crop_video: "recorte",
    loop_video: "refazer", add_text: "texto", burn_subtitles: "balao",
};

/** SVG do ícone pelo nome; o tamanho acompanha a fonte quando não é informado. */
function icone(nome, tamanho = "1.2em") {
    return `<svg class="ic ic-${nome}" width="${tamanho}" height="${tamanho}" viewBox="0 0 24 24" aria-hidden="true">${TRACOS[nome] || ""}</svg>`;
}

const LOGO = `<svg class="logo" width="34" height="34" viewBox="0 0 32 32" aria-hidden="true">
    <defs><linearGradient id="logo-cor" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" stop-color="#7c5cff"/><stop offset=".55" stop-color="#ff5fa2"/><stop offset="1" stop-color="#ffb547"/></linearGradient></defs>
    <rect width="32" height="32" rx="10" fill="url(#logo-cor)"/>
    <path fill="#fff" d="M10.500 10v12l10-6z"/>
    <path class="a-pisca" fill="#fff" d="M23 4c.35 2.500 1.500 3.650 4 4-2.500.350-3.650 1.500-4 4-.350-2.500-1.500-3.650-4-4 2.500-.350 3.650-1.500 4-4Z"/>
</svg>`;

/** Troca os `data-ic` escritos no HTML pelo desenho. */
function pintarIcones(raiz = document) {
    for (const no of raiz.querySelectorAll("[data-ic]")) {
        no.innerHTML = no.dataset.ic === "logo" ? LOGO : icone(no.dataset.ic, no.dataset.tam);
    }
}

pintarIcones();

/* o brilho dos cartões segue o ponteiro */
document.addEventListener("pointermove", (e) => {
    const cartao = e.target.closest?.(".cartao, .poster");
    if (!cartao) return;
    const caixa = cartao.getBoundingClientRect();
    cartao.style.setProperty("--x", `${e.clientX - caixa.left}px`);
    cartao.style.setProperty("--y", `${e.clientY - caixa.top}px`);
});
