"""
Freio por temperatura: roda dentro do ComfyUI e faz pausas curtas entre os blocos do modelo.

A conta é a mesma, então a imagem sai igual; só demora mais. Existe porque numa RX 9060 XT o
ponto mais quente do chip passou de 110 °C em menos de um minuto de carga (2026-12-29) e o
driver já vinha travando (erro 141). Só lê placas AMD no Windows; nas outras não faz nada.

`CLIPMIND_TEMPERATURA_ALVO` muda o alvo em °C (padrão 90); `0` desliga o freio.
"""

import ctypes
import logging
import os
import sys
import time

NODE_CLASS_MAPPINGS: dict = {}

ALVO_PADRAO = 90.0
FAIXA = 10.0  # começa a frear tantos graus antes do alvo
PAUSA_MAXIMA = 6.0
ESPERA_CRITICA = 30.0
# Blocos que levam de décimos a poucos segundos: pausa curta o bastante para o chip não disparar.
BLOCOS = {
    "WanSelfAttention", "WanT2VCrossAttention", "WanI2VCrossAttention", "WanFeedForward",
    "WanAttentionBlock", "SingleStreamAttention", "ResidualBlock", "AttentionBlock",
    "DoubleStreamBlock", "SingleStreamBlock", "T5Block",
}
_BORDA, _PONTO_QUENTE = 8, 27  # índices do PMLog da AMD


def calcular_pausa(trabalho: float, temperatura: float, alvo: float) -> float:
    """Segundos parados depois de `trabalho` segundos de placa: zero na faixa fria."""
    excesso = temperatura - (alvo - FAIXA)
    if excesso <= 0:
        return 0.0
    return min(trabalho * excesso / 5.0, PAUSA_MAXIMA)


def abrir_sensor():
    """Função que devolve a temperatura do ponto mais quente em °C, ou None sem sensor."""
    if os.name != "nt":
        return None

    class Leitura(ctypes.Structure):
        _fields_ = [("existe", ctypes.c_int), ("valor", ctypes.c_int)]

    class Registro(ctypes.Structure):
        _fields_ = [("tamanho", ctypes.c_int), ("sensores", Leitura * 256)]

    guardados = []

    def alocar(tamanho):
        bloco = ctypes.create_string_buffer(tamanho)
        guardados.append(bloco)
        return ctypes.addressof(bloco)

    try:
        adl = ctypes.WinDLL("atiadlxx.dll")
        alocador = ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_int)(alocar)
        contexto = ctypes.c_void_p()
        if adl.ADL2_Main_Control_Create(alocador, 1, ctypes.byref(contexto)) != 0:
            return None
    except (OSError, AttributeError):
        return None

    def ler():
        maior = None
        for indice in range(8):
            registro = Registro()
            if adl.ADL2_New_QueryPMLogData_Get(contexto, indice, ctypes.byref(registro)) != 0:
                continue
            for sensor in (_PONTO_QUENTE, _BORDA):
                leitura = registro.sensores[sensor]
                if leitura.existe:
                    maior = max(maior or 0, leitura.valor)
                    break
        return maior

    ler.vivos = (guardados, alocador)  # o driver guarda o ponteiro do alocador
    return ler if ler() else None


class Freio:
    def __init__(self, ler, sincronizar, alvo, dormir=time.sleep, relogio=time.monotonic):
        self.ler, self.sincronizar, self.alvo = ler, sincronizar, alvo
        self.dormir, self.relogio = dormir, relogio
        self.fim = relogio()
        self.aviso, self.maxima, self.parado = self.fim, 0, 0.0

    def __call__(self, *_):
        # sem esperar a placa, a fila dela continua cheia e a pausa não esfria nada
        self.sincronizar()
        trabalho = min(self.relogio() - self.fim, 3.0)
        temperatura = self.ler() or 0
        self.maxima = max(self.maxima, temperatura)
        pausa = calcular_pausa(trabalho, temperatura, self.alvo)
        if pausa > 0.005:
            self.dormir(pausa)
            self.parado += pausa
        if temperatura >= self.alvo + 5:
            limite = self.relogio() + ESPERA_CRITICA
            while self.relogio() < limite and (self.ler() or 0) > self.alvo - FAIXA:
                self.dormir(0.5)
                self.parado += 0.5
        self.fim = self.relogio()
        if self.fim - self.aviso >= 60:
            logging.info("ClipMind freio: máxima %s °C, %.0f s parado", self.maxima, self.parado)
            self.aviso, self.maxima, self.parado = self.fim, 0, 0.0


def instalar() -> bool:
    alvo = float(os.getenv("CLIPMIND_TEMPERATURA_ALVO") or ALVO_PADRAO)
    ler = abrir_sensor() if alvo > 0 else None
    if ler is None:
        logging.info("ClipMind freio: desligado (sem sensor AMD ou alvo 0)")
        return False
    import torch
    from torch.nn.modules.module import register_module_forward_hook

    freio = Freio(ler, torch.cuda.synchronize, alvo)
    register_module_forward_hook(
        lambda modulo, _e, _s: freio() if type(modulo).__name__ in BLOCOS else None
    )
    logging.info("ClipMind freio: ligado, alvo %.0f °C", alvo)
    return True


if "comfy.model_management" in sys.modules:  # carregado pelo ComfyUI, não por um teste
    instalar()
