"""corpus v2 first-wave picks: genre grid x coverage (oz approved dec 12 2026).

one voice per cell x 2-4 tracks, must-haves included (Toots & the Maytals,
Alan Watts, Jello Biafra, Tommy Wright III, Diggy Graves), acceptance pair
first. each pick: (cell, artist, title, youtube search query).
selection rules: recognizable voice, clear diction, common-word density,
avoid heavy autotune/gang vocals. all private_only (spec section 11).
"""

PICKS = [
    # acceptance pair first (spec section 12)
    ("acceptance", "Adele", "Rolling in the Deep", "Adele Rolling in the Deep official audio"),
    ("acceptance", "Radiohead", "Creep", "Radiohead Creep official audio"),
    ("acceptance", "Radiohead", "Fake Plastic Trees", "Radiohead Fake Plastic Trees official audio"),
    # soul / r&b
    ("soul", "Aretha Franklin", "Respect", "Aretha Franklin Respect official audio"),
    ("soul", "Aretha Franklin", "Think", "Aretha Franklin Think official audio"),
    ("soul", "Aretha Franklin", "I Say a Little Prayer", "Aretha Franklin I Say a Little Prayer official audio"),
    # classic country
    ("country", "Johnny Cash", "Folsom Prison Blues", "Johnny Cash Folsom Prison Blues official audio"),
    ("country", "Johnny Cash", "Ring of Fire", "Johnny Cash Ring of Fire official audio"),
    ("country", "Johnny Cash", "I Walk the Line", "Johnny Cash I Walk the Line official audio"),
    # folk
    ("folk", "Bob Dylan", "Like a Rolling Stone", "Bob Dylan Like a Rolling Stone official audio"),
    ("folk", "Bob Dylan", "Tangled Up in Blue", "Bob Dylan Tangled Up in Blue official audio"),
    ("folk", "Bob Dylan", "Blowin' in the Wind", "Bob Dylan Blowin in the Wind official audio"),
    # rock
    ("rock", "David Bowie", "Heroes", "David Bowie Heroes official audio"),
    ("rock", "David Bowie", "Starman", "David Bowie Starman official audio"),
    ("rock", "David Bowie", "Life on Mars?", "David Bowie Life on Mars official audio"),
    # punk
    ("punk", "The Clash", "London Calling", "The Clash London Calling official audio"),
    ("punk", "The Clash", "Train in Vain", "The Clash Train in Vain official audio"),
    ("punk", "The Clash", "Should I Stay or Should I Go", "The Clash Should I Stay or Should I Go official audio"),
    # metal
    ("metal", "Dio", "Holy Diver", "Dio Holy Diver official audio"),
    ("metal", "Dio", "Rainbow in the Dark", "Dio Rainbow in the Dark official audio"),
    ("metal", "Dio", "The Last in Line", "Dio The Last in Line official audio"),
    # blues
    ("blues", "Etta James", "At Last", "Etta James At Last official audio"),
    ("blues", "Etta James", "I'd Rather Go Blind", "Etta James Id Rather Go Blind official audio"),
    ("blues", "Etta James", "Something's Got a Hold on Me", "Etta James Somethings Got a Hold on Me official audio"),
    # jazz vocal
    ("jazz", "Nina Simone", "Feeling Good", "Nina Simone Feeling Good official audio"),
    ("jazz", "Nina Simone", "I Put a Spell on You", "Nina Simone I Put a Spell on You official audio"),
    ("jazz", "Nina Simone", "My Baby Just Cares for Me", "Nina Simone My Baby Just Cares for Me official audio"),
    # pop female (Adele extras: hello = coverage word corpus v1 lacks)
    ("pop-female", "Adele", "Hello", "Adele Hello official audio"),
    ("pop-female", "Adele", "Someone Like You", "Adele Someone Like You official audio"),
    ("pop-female", "Madonna", "Like a Prayer", "Madonna Like a Prayer official audio"),
    # pop male
    ("pop-male", "Prince", "Purple Rain", "Prince Purple Rain official audio"),
    ("pop-male", "Prince", "Kiss", "Prince Kiss official audio"),
    ("pop-male", "Prince", "Raspberry Beret", "Prince Raspberry Beret official audio"),
    # hip-hop + must-haves
    ("hip-hop", "Rakim", "Paid in Full", "Eric B Rakim Paid in Full official audio"),
    ("hip-hop", "Rakim", "Microphone Fiend", "Eric B Rakim Microphone Fiend official audio"),
    ("hip-hop", "Tommy Wright III", "Still Pimpin", "Tommy Wright III Still Pimpin"),
    ("hip-hop", "Tommy Wright III", "Meet Yo Maker", "Tommy Wright III Meet Yo Maker"),
    ("hip-hop", "Diggy Graves", "Bump in the Night", "Diggy Graves Bump in the Night"),
    ("hip-hop", "Diggy Graves", "The Exorcism of Diggy Graves", "Diggy Graves Exorcism"),
    # reggae + must-have
    ("reggae", "Bob Marley", "Redemption Song", "Bob Marley Redemption Song official audio"),
    ("reggae", "Bob Marley", "Three Little Birds", "Bob Marley Three Little Birds official video"),
    ("reggae", "Toots & the Maytals", "Pressure Drop", "Toots and the Maytals Pressure Drop official audio"),
    ("reggae", "Toots & the Maytals", "54-46 Was My Number", "Toots and the Maytals 54-46 Was My Number"),
    ("reggae", "Toots & the Maytals", "Funky Kingston", "Toots and the Maytals Funky Kingston official audio"),
    # electronic / synth vocal
    ("electronic", "Björk", "Hyperballad", "Bjork Hyperballad official audio"),
    ("electronic", "Björk", "Army of Me", "Bjork Army of Me official audio"),
    ("electronic", "Björk", "It's Oh So Quiet", "Bjork Its Oh So Quiet official audio"),
    # opera
    ("opera", "Luciano Pavarotti", "Nessun Dorma", "Pavarotti Nessun Dorma official audio"),
    ("opera", "Luciano Pavarotti", "La donna è mobile", "Pavarotti La donna e mobile official audio"),
    # spoken word must-haves (shorter talks; coverage gold)
    ("spoken", "Alan Watts", "The Real You", "Alan Watts the real you talk"),
    ("spoken", "Alan Watts", "Letting Go", "Alan Watts letting go talk"),
    ("spoken", "Alan Watts", "The Dream of Life", "Alan Watts dream of life talk"),
    ("spoken", "Jello Biafra", "Names for Bands", "Jello Biafra spoken word names for bands"),
    ("spoken", "Jello Biafra", "Tales from the Trial (excerpt)", "Jello Biafra Tales from the Trial"),
]
