"""
Voices of VoxCPM2 designed from a description: an ordinary adult talking to a device at home, no acting words
('animated', 'expressive'), one voice per seed.

German text gets a German description, any other text an English one.
"""
import random

GENDERS = ('male', 'female')
AGES = ('young', 'thirties', 'middle', 'older')
QUALITIES = ('plain', 'husky', 'soft', 'clear', 'nasal', 'warm', 'raspy')
PACES = ('normal', 'fast', 'slow')
MANNERS = ('casual', 'matter', 'tired', 'relaxed', 'hurried', 'calm')
SETTINGS = ('speaker', 'phone', 'laptop', 'room')

ENGLISH = dict(
    who={('male', 'young'): 'A young man', ('female', 'young'): 'A young woman',
         ('male', 'thirties'): 'A man in his thirties', ('female', 'thirties'): 'A woman in her thirties',
         ('male', 'middle'): 'A middle-aged man', ('female', 'middle'): 'A middle-aged woman',
         ('male', 'older'): 'An older man', ('female', 'older'): 'An older woman'},
    quality=dict(plain='plain', husky='slightly husky', soft='soft', clear='clear', nasal='slightly nasal', warm='warm',
                 raspy='slightly raspy'),
    pace=dict(normal='at a normal pace', fast='a little fast', slow='a little slowly'),
    manner=dict(casual='casually', matter='in a matter-of-fact way', tired='a bit tiredly', relaxed='in a relaxed way',
                hurried='a little hurriedly', calm='calmly'),
    setting=dict(speaker='like someone giving a command to a smart speaker at home',
                 phone='like a voice message recorded on a phone', laptop="into a laptop microphone at arm's length",
                 room='from across a small room'),
    tail='Natural everyday speech, not a voice actor, no exaggerated intonation.',
    template='{who} with an ordinary, {quality} voice speaks {pace} and {manner}, {setting}. {tail}',
)

GERMAN = dict(
    who={('male', 'young'): 'Ein junger Mann', ('female', 'young'): 'Eine junge Frau',
         ('male', 'thirties'): 'Ein Mann in den Dreißigern', ('female', 'thirties'): 'Eine Frau in den Dreißigern',
         ('male', 'middle'): 'Ein Mann mittleren Alters', ('female', 'middle'): 'Eine Frau mittleren Alters',
         ('male', 'older'): 'Ein älterer Mann', ('female', 'older'): 'Eine ältere Frau'},
    quality=dict(plain='schlichten', husky='leicht heiseren', soft='weichen', clear='klaren', nasal='leicht nasalen',
                 warm='warmen', raspy='leicht rauen'),
    pace=dict(normal='in normalem Tempo', fast='etwas schnell', slow='etwas langsam'),
    manner=dict(casual='locker', matter='sachlich', tired='etwas müde', relaxed='entspannt', hurried='etwas eilig', calm='ruhig'),
    setting=dict(speaker='wie jemand, der zu Hause einem Smart Speaker einen Befehl gibt',
                 phone='wie eine Sprachnachricht, die mit dem Handy aufgenommen wurde',
                 laptop='in ein Laptop-Mikrofon auf Armlänge', room='quer durch einen kleinen Raum'),
    tail='Natürliche Alltagssprache, kein professioneller Sprecher, keine übertriebene Betonung.',
    template='{who} mit einer gewöhnlichen, {quality} Stimme spricht {pace} und {manner}, {setting}. {tail}',
)


def attributes(seed: int) -> dict:
    rnd = random.Random(seed)
    result = dict(gender=rnd.choice(GENDERS), age=rnd.choice(AGES), quality=rnd.choice(QUALITIES), pace=rnd.choice(PACES),
                  manner=rnd.choice(MANNERS), setting=rnd.choice(SETTINGS))
    if result['pace'] == 'slow' and result['manner'] == 'hurried':
        result['manner'] = 'calm'
    return result


def description(seed: int, language: str) -> str:
    """The description of the voice `seed` for a text in the locale `language`"""
    words = GERMAN if language.startswith('de') else ENGLISH
    a = attributes(seed)
    return words['template'].format(
        who=words['who'][a['gender'], a['age']], quality=words['quality'][a['quality']], pace=words['pace'][a['pace']],
        manner=words['manner'][a['manner']], setting=words['setting'][a['setting']], tail=words['tail'],
    )
