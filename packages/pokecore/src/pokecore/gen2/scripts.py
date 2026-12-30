"""The numbers of the map script commands in Gold, Silver and Crystal (ScriptCommandTable)."""
# As Gold and Silver count them.
COMMANDS = {'iffalse': 0x08, 'giveitem': 0x1F, 'takemoney': 0x23, 'fruittree': 0x9A}
# Crystal has one command more, farjumptext, at this number.
FARJUMPTEXT = 0x52


def command(version, name):
    number = COMMANDS[name]
    return number + (version == 'crystal' and number >= FARJUMPTEXT)
