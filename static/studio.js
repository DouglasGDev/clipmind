/* Utilidades das telas do estúdio (início e séries). */
"use strict";

const $ = (seletor, raiz = document) => raiz.querySelector(seletor);
const esc = (texto) => String(texto ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
));

const NOMES_VOZ = {
    "kokoro:pf_dora": "Dora · feminina",
    "kokoro:pm_alex": "Alex · masculina",
    "kokoro:pm_santa": "Santa · masculina",
    "piper:pt_BR-cadu-medium": "Cadu · masculina",
    "piper:pt_BR-jeff-medium": "Jeff · masculina",
    "piper:pt_BR-faber-medium": "Faber · masculina",
    "piper:pt_BR-helena-medium": "Helena · feminina",
};
const nomeVoz = (id) => {
    if (NOMES_VOZ[id]) return NOMES_VOZ[id];
    if (id?.startsWith("qwen:")) return `Voz criada · ${id.slice(5).split("-").at(-1)}`;
    if (!id?.startsWith("cb:")) return id;
    const base = NOMES_VOZ[`piper:${id.slice(3)}`];
    return base ? `${base.split(" ·")[0]} · fala natural` : `Voz gravada · ${id.split("-").at(-1)}`;
};
const NOMES_FORMATO = { vertical: "Vertical 9:16", horizontal: "Horizontal 16:9" };

async function api(url, { method = "GET", corpo, formulario } = {}) {
    const opcoes = { method };
    if (formulario) {
        opcoes.body = formulario;
    } else if (corpo !== undefined) {
        opcoes.headers = { "Content-Type": "application/json" };
        opcoes.body = JSON.stringify(corpo);
    }
    const resposta = await fetch(url, opcoes);
    const dados = await resposta.json().catch(() => ({}));
    if (!resposta.ok) {
        throw new Error(typeof dados.detail === "string" ? dados.detail : `Erro ${resposta.status}`);
    }
    return dados;
}

function avisar(mensagem, tipo = "info") {
    const item = document.createElement("div");
    item.className = tipo;
    item.textContent = mensagem;
    $("#avisos").append(item);
    setTimeout(() => item.remove(), tipo === "erro" ? 10000 : 4500);
}

const falhou = (erro) => avisar(erro.message, "erro");

/** Vídeo em tela cheia por cima da página; fechar para o som. */
function tocar(url, titulo) {
    const janela = document.createElement("dialog");
    janela.className = "player";
    janela.innerHTML = `<video src="${esc(url)}" controls autoplay playsinline aria-label="${esc(titulo)}"></video>
        <div class="rodape"><button type="button" class="botao pequeno">Fechar</button></div>`;
    janela.querySelector("button").addEventListener("click", () => janela.close());
    janela.addEventListener("close", () => janela.remove());
    document.body.append(janela);
    janela.showModal();
}

const avatarHtml = (imagem, nome, cor) =>
    `<span class="avatar" style="border-color:${esc(cor)}">${imagem ? `<img src="${esc(imagem)}" alt="">` : esc((nome || "?")[0])}</span>`;
