"""Players see one entry for offline and one for online play: join() puts the parts of build_patches.py together. The patch lines stay as they are, in their order.
The names and descriptions that players read stand here: no quotation marks, no < or >."""
import re
PART = re.compile(r'    <Metadata .*?    </Metadata>\n', re.S)
SERVER = 'Play together on a server of your own. Skips the end-of-service screen. The server keeps your saves and Happy Jewels, and chooses the events. '
ONE = {  # key: (which parts, how many, name, description)
    'offline': (r'Offline \d/3: ', 3, 'Play Offline', 'Singleplayer and local co-op supported. Bypasses the end-of-service screen and keeps your saves on your device.'),
    'online': (r'Online \d/4: ', 4, 'Play Online', {
        True: SERVER + 'Signs in with the ShadNet login of your shadPS4 user, on the server in the network settings of shadPS4. Nothing about you is in this file.',
        False: SERVER + 'This file holds the address of the server and the key of your account: do not share it.'}),
    'between': (r'Smooth FPS \d/4: ', 4, 'Smooth FPS Patch', 'shadPS4 only. NOTE: to make this work, set the vblank frequency to double your desired FPS in the experimental settings of Happy Dungeons\' game-specific settings. Draws extra frames between game actions, making the game very smooth. Incurs a performance impact.')}

SMALL = ('Graphics: Smaller picture', 'Lower resolution: 960 x 540',
         'For weaker devices. Makes the game draw at 960 x 540 resolution, and enlarges it to 1920 x 1080. Less sharp, HUD and text too. Do not enable this with other patches that change game resolution.')


def field(part, what):
    return re.search(r'\b%s="([^"]*)"' % what, part)[1]


def key_of(name):
    return next((k for k, (_, _, n, _) in ONE.items() if n == name), None)


def join(xml):
    "the same file with one entry in place of the parts of each patch; a file without such parts stays as it is"
    for pattern, many, name, note in ONE.values():
        parts = [p for p in PART.findall(xml) if re.match(pattern, field(p, 'Name'))]
        if not parts:
            continue
        assert len(parts) == many and all(field(p, 'isEnabled') == 'true' for p in parts), 'all %d parts of %s have to be there and on' % (many, name)
        if isinstance(note, dict):
            note = note['shadNet login' in field(parts[-1], 'Note')]
        first = called(parts[0], name, note)
        end = first.index('        </PatchList>')
        inside = [re.search(r'<PatchList>\n(.*?)        </PatchList>', p, re.S)[1] for p in parts[1:]]
        new = first[:end] + ''.join(inside) + first[end:]
        assert re.findall('<Line .*?>', new) == [x for p in parts for x in re.findall('<Line .*?>', p)]
        for p in parts[1:]:
            xml = xml.replace(p, '', 1)
        xml = xml.replace(parts[0], new, 1)
    return PART.sub(lambda m: called(m[0], *SMALL[1:]) if field(m[0], 'Name').startswith(SMALL[0]) else m[0], xml)


def called(part, name, note):
    "the part with this name and description"
    assert not set('<>"') & set(name + note)
    part = re.sub(r'\bName="[^"]*"', lambda m: 'Name="%s"' % name, part, count=1)
    return re.sub(r'\bNote="[^"]*"', lambda m: 'Note="%s"' % note, part, count=1)


LIGHTS = 'shadPS4: Disable light-based emulator crashes'


def crash_to_fixes(fixes, *others):
    "(game fixes, offline, online): the shadPS4 fix for crashing lights goes from the others into the game fixes"
    found = [[p for p in PART.findall(x) if field(p, 'Name').startswith(LIGHTS)] for x in others]
    assert all(len(p) == 1 and p == found[0] for p in found) and LIGHTS not in fixes
    return fixes.replace('</Patch>', found[0][0] + '</Patch>'), *(x.replace(p[0], '') for x, p in zip(others, found))


def small_to_sizes(lighter, resolution):
    "(lighter graphics, resolution patch): 960 x 540 goes from the first file to the front of the second"
    small = [p for p in PART.findall(join(lighter)) if field(p, 'Name') == SMALL[1]]
    assert len(small) == 1
    first = PART.search(resolution).start()
    return join(lighter).replace(small[0], ''), resolution[:first] + small[0] + resolution[first:]
