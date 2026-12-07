"""Bundled `poses` package: `sys.pose_feature` prototype.

Provides a feature object (`feature = True`) that players can attach with
`@add-feature` to use `wave`, `bow`, and `hug <person>` anywhere, with
customizable message properties for builders who subclass it.
"""

from moot.core.prototype import REACH, SAY_MSG, Package, Prototype, command, declare, message, rc

VERSION = 8  # Increment whenever this package changes.

WAVE = command(
    '''
    def wave():
        """Wave to everyone here."""
        # Pass player as an object for {name} so message() returns a Text with the player marked.
        _say(player, this, 'wave_msg', 'owave_msg', {'name': player})
    '''
    + SAY_MSG,
    "wave",
)

BOW = command(
    '''
    def bow():
        """Bow to everyone here."""
        # Pass player as an object for {name} so message() returns a Text with the player marked.
        _say(player, this, 'bow_msg', 'obow_msg', {'name': player})
    '''
    + SAY_MSG,
    "bow",
)

HUG = command(
    '''
    def hug(person: Person):
        """Hug someone here.

        - Everyone here sees it.
        """
        # Command parsing only passes a player here, but an override calling inherited() could pass
        # any object, so verify person is in reach.
        if person == player:
            # make_text() automatically fills in the player's marked {name} and pronouns.
            _tell(player, 'You hug yourself.', make_text('{name} hugs {themself}.'))
            return
        if not in_reach(player, person):
            _not_here(person)
        fields = {'person': person}  # Passed as an Obj so {person} is marked in Text output.
        _say(player, this, 'hug_msg', 'ohug_msg', fields, person)
        said = this.message('hugged_msg', fields, player)
        if said:
            person.tell(said)
    '''
    + SAY_MSG
    + REACH,
    "hug <person>",
)

POSE_MESSAGES = {
    "wave_msg": message("You wave.", "What someone who waves is told."),
    "owave_msg": message("{name} waves.", "What the others in the room see as someone waves."),
    "bow_msg": message("You bow.", "What someone who bows is told."),
    "obow_msg": message("{name} bows.", "What the others in the room see as someone bows."),
    "hug_msg": message("You hug {person}.", "What someone who hugs is told."),
    "ohug_msg": message("{name} hugs {person}.", "What the others in the room see as someone hugs."),
    "hugged_msg": message("{name} hugs you.", "What the person who is hugged is told."),
}

POSE_FEATURE = Prototype(
    "pose_feature",
    "social poses",
    "Social poses to wave, bow and hug anywhere. @add-feature it to use them. Make your own from it to "
    "change what they say.",
    parent="thing",
    props={"feature": rc(True), **{name: rc(d["default"]) for name, d in POSE_MESSAGES.items()}},
    verbs=(WAVE, BOW, HUG),
    declarations={
        **POSE_MESSAGES,
        "feature": declare(
            "bool",
            "Whether anyone can @add-feature it to wave, bow and hug anywhere.",
            default=True,
        ),
    },
    gallery=True,
)

KINDS = ()

# Package and verb fingerprints for the current baseline version.
VERSIONS: dict[int, str] = {
    8: "285c8ef4b0b78d65",
}
SHIPPED: dict[str, tuple[str, ...]] = {
    "pose_feature:wave": ("0c0ea436d260477e",),
    "pose_feature:bow": ("11d3feaba184e955",),
    "pose_feature:hug": ("220b1247fc5ad8cf",),
}

PACKAGE = Package(
    "poses",
    VERSION,
    "The social poses, a feature anyone can add to wave, bow and hug anywhere.",
    (POSE_FEATURE,),
    KINDS,
    VERSIONS,
    SHIPPED,
)
