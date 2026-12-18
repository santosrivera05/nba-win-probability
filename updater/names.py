"""Name normalisation used to join Basketball-Reference, ESPN and NBA names (same rules as game_winner/match.py)."""
import re, unicodedata

ALIAS = {'nicolas claxton': 'nic claxton', 'ron holland': 'ronald holland', 'cameron reynolds': 'cam reynolds',
         'nate mensah': 'nathan mensah', 'tre scott': 'trevon scott', 'enes kanter': 'enes freedom',
         'kj martin': 'kenyon martin', 'mike l james': 'mike james', 'walter lemon': 'walt lemon',
         'nigel hayes davis': 'nigel hayes', 'ruben nembhard': 'rj nembhard', 'cui cui': 'cui yongxi',
         'herb jones': 'herbert jones', 'gg jackson ii': 'gg jackson', 'jimmy butler iii': 'jimmy butler',
         'alex sarr': 'alexandre sarr', 'carlton carrington': 'bub carrington'}

def norm(s):
    s = unicodedata.normalize('NFKD', str(s)).encode('ascii', 'ignore').decode().lower()
    s = re.sub(r"[.'`,*]", "", s).replace('-', ' ')
    t = s.split()
    while len(t) > 2 and t[-1] in ('jr', 'sr', 'ii', 'iii', 'iv', 'v'):
        t = t[:-1]
    if len(t) == 2 and t[-1] in ('jr', 'sr', 'ii', 'iii', 'iv'):
        t = t[:-1]
    s = " ".join(t)
    return ALIAS.get(s, s)
