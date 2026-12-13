"""Small, shared command normalization; no fuzzy execution or shell rewriting."""
import re

ALIASES={
    'steam':('steam','s t e a m','s.t.e.a.m','stiim','stim'),
    'dolphin':('dolphin','d o l p h i n','dolfin'),
    'brave':('brave','b r a v e','breyv'),
    'discord':('discord','d i s c o r d','diskord'),
    'cs2':('cs2','c s 2','c.s.2','si es iki'),
    'whatsapp':('whatsapp','whats app','vatsap'),
}

def normalize_command(text):
    # Only a complete known launch command is rewritten. Arbitrary notes,
    # package names, paths and parameters are kept verbatim.
    match=re.fullmatch(r"\s*(.+?)\s*[,.:!?]*\s+(aç|başlat|çalıştır)[.!?]*\s*",text,re.I)
    if not match:return text
    name=match[1].casefold().strip(' .,:!?')
    if re.fullmatch(r'(?:[a-z0-9][ .]+)+[a-z0-9]',name):name=re.sub(r'[ .]+','',name)
    for canonical,forms in ALIASES.items():
        if name in forms:return canonical+' '+match[2].casefold()
    return text


def cancel_request(text):
    from .network.relevance import fold
    value=fold(text).strip(' .?!,')
    return bool(re.fullmatch(r'(?:yaver[, ]+)?(?:simdilik\s+|hmm\s+tamam\s+)?(?:bosver|vazgectim|vazgec|iptal(?:\s+et)?)',value))
