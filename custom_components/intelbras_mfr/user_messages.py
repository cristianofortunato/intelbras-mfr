"""Translate technical messages for display without interpreting operation outcomes."""
import re


def readable(value):
    if not isinstance(value, str):
        return ''
    value = re.sub(r'\bRX\s*[0-9A-F]{2}(?:/[0-9A-F]{2})*\b', 'resposta da fechadura', value, flags=re.I)
    value = re.sub(r'\bTX\s*[0-9A-F]{2}(?:/[0-9A-F]{2})*\b', 'comando à fechadura', value, flags=re.I)
    value = re.sub(r'\s*\(0x(?:CD|CE|CF|36|37|24)\)', '', value, flags=re.I)
    value = re.sub(r'\b0x(?:CD|CE|CF|36|37|24)\b', 'da operação', value, flags=re.I)
    value = re.sub(r'\bCE/00\b', 'alteração de permissões', value)
    value = re.sub(r'\bCD/00\b', 'cadastro de pessoa', value)
    value = re.sub(r'\bCF/00\b', 'exclusão de pessoa', value)
    value = re.sub(r'^(CE|CD|CF)(?=[: ](?: |confirm|rejeit|inconclus|sem|penden|falh|não))', lambda m: {'CE':'Alteração de permissões','CD':'Cadastro de pessoa','CF':'Exclusão de pessoa'}[m[0]], value)
    value = re.sub(r'\bFE\b', 'cancelamento', value)
    if value:
        value = value[0].upper() + value[1:]
    return value.replace('Nenhum TX solicitado', 'Nenhum comando solicitado').replace('Registry', 'registro local').replace('em timeout', 'se o resultado for inconclusivo')
