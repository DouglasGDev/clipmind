"""As regras que prendem quem assiste: o que a conferência acusa e o que ela deixa passar."""
from engine import envolvimento as en


def _ep(*falas, titulo="A Cadeira Tava Quente", ganchos=("quem sentou ali?",), acao="sweeping"):
    return {"titulo": titulo, "ganchos": list(ganchos), "cenas": [
        {"acao": acao, "falas": [{"quem": q, "texto": t} for q, t in falas]},
    ]}


BOM = _ep(
    ("texugo", "Alguém sentou na minha cadeira!"),
    ("dona-coruja", "Que cadeira, meu bem?"),
    ("texugo", "Essa aqui. Ela tá quente?!"),
)


def test_roteiro_bom_nao_tem_defeito():
    assert en.conferir(BOM, "narrador", {"dona-coruja"}) == []


def test_abertura_morna_e_acusada():
    achados = " ".join(en.conferir(
        _ep(("narrador", "Bom dia, era uma vez uma barbearia muito tranquila num bairro bem pequeno e feliz."),
            ("texugo", "Quem foi?!")), "narrador"))
    for trecho in ("narrador abre", "cumprimento", "primeira fala passa", "não é um susto"):
        assert trecho in achados
    ave = en.conferir(_ep(("dona-coruja", "Socorro!"), ("texugo", "O quê?!")), "narrador", {"dona-coruja"})
    assert len(ave) == 1 and "ave" in ave[0]


def test_final_sem_vontade_de_ver_o_proximo_e_acusado():
    achados = " ".join(en.conferir(
        _ep(("texugo", "Sumiu!"), ("narrador", "E todos viveram felizes."), ganchos=()), "narrador"))
    for trecho in ("narrador fecha", "última fala", "gancho"):
        assert trecho in achados


def test_titulo_e_fala_repetidos_de_outro_episodio():
    velho = _ep(("texugo", "Eu paguei em quarenta e oito vezes!"), ("texugo", "Que foi?"))
    novo = _ep(("texugo", "Sumiu tudo!"), ("dona-coruja", "Eu paguei em quarenta e oito vezes."),
               ("texugo", "Que foi?"), titulo="A cadeira tava quente!")
    achados = en.conferir(novo, "narrador", anteriores=[velho])
    assert len(achados) == 2 and "já foi usado" in achados[0] and "repetida" in achados[1]


def test_monologo_cena_parada_e_roteiro_curto():
    achados = " ".join(en.conferir(
        _ep(*[("texugo", f"Cadê o pente número {i}?") for i in range(5)], acao=""),
        "narrador", falas_pedidas=20))
    for trecho in ("fala sozinho", "sem `acao`", "Só 5 falas"):
        assert trecho in achados
