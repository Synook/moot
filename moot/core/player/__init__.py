"""Generic player prototype (``PLAYER``) assembled from focused verb submodules."""

from moot.core.player.comms import (
    AWAY,
    BACK,
    DELETE_MESSAGES,
    LASTLOG,
    PAGE,
    PLAYER_GET_DISPLAY_CONTENTS,
    PLAYER_LOOK_SELF,
    QUIT,
    READ_MESSAGES,
    REPLY,
    REPORT_MESSAGE,
    SEND_MESSAGE,
    SHOW_INBOX,
    WHISPER,
    WHO,
)
from moot.core.player.help import HELP
from moot.core.player.moderation import GAG, GAGS, REPORT, UNGAG
from moot.core.player.movement import ADD_ROOM, GO_TO, JOIN, REMOVE_ROOM, SHOW_ROOMS
from moot.core.player.profile import (
    ADD_FEATURE,
    CAME_ONLINE,
    CONNECT_MSG,
    DISCONNECT_MSG,
    EXAMINE,
    FEATURES_LIST,
    GRANTS,
    HOME,
    INVENTORY,
    MAKE_HOME,
    NAME_MARKS,
    NAME_MAX,
    NAME_MIN,
    NAME_RULES,
    ON_MOVE,
    REMOVE_FEATURE,
    RESERVED_NAMES,
    SET_HOME,
    SET_NAME,
    SET_PRONOUNS,
    TELL,
    WENT_OFFLINE,
)
from moot.core.prototype import Prop, Prototype, declare, rc
from moot.core.things import DROP_THINGS, GIVE_THINGS, TAKE_THINGS

PLAYER = Prototype(
    "player",
    "generic player",
    "A person with no description yet.",
    # Wizard-writable properties (`home`, `quota_objects`, `quota_schedules`, `grants`):
    # - `home` is modified only through `set_home`; `make_player` also assigns wizard-owned `name`/`home`.
    # - `quota_objects` / `quota_schedules` override world defaults when non-None (`@quota` / admin API).
    # - `grants` stores non-wizard grants (`admin`, `programmer`) that attach core command sets.
    # Private owner-writable (`c`, not `r`) properties:
    # - `gagged` lists players muted by `tell` (`@gag`).
    # - `rooms` lists bookmarked destinations for `@go` (`@addroom`/`@rmroom`/`@rooms`).
    # Public owner-writable (`rc`) properties:
    # - `pronouns` controls message substitution (`@pronouns`).
    # - `features` lists objects whose commands follow the player (`@add-feature`).
    # - `away_msg` holds the active `@away` note (`""` when back; cleared on the next command).
    props={
        "home": None,
        "quota_objects": None,
        "quota_schedules": None,
        "grants": [],
        "gagged": Prop([], "c"),
        "pronouns": rc("they"),
        "features": rc([]),
        "away_msg": rc(""),
        "rooms": Prop([], "c"),
        # Room announcements emitted by `came_online` and `went_offline`.
        "connect_msg": rc(CONNECT_MSG),
        "disconnect_msg": rc(DISCONNECT_MSG),
        # Publicly readable, wizard-owned timestamps updated by the world server on connect/disconnect
        # (`None` until first connection).
        "last_connect_time": None,
        "last_disconnect_time": None,
    },
    verbs=(
        TELL,
        INVENTORY,
        TAKE_THINGS,  # take, drop and give a list of things, each by its own (moot.core.things)
        DROP_THINGS,
        GIVE_THINGS,
        HOME,
        GO_TO,
        ADD_ROOM,
        REMOVE_ROOM,
        SHOW_ROOMS,
        JOIN,
        SET_HOME,
        MAKE_HOME,
        WHO,
        LASTLOG,
        SET_NAME,
        GRANTS,
        EXAMINE,
        GAG,
        UNGAG,
        GAGS,
        REPORT,
        PLAYER_LOOK_SELF,  # pronouns and features, and how they look
        PLAYER_GET_DISPLAY_CONTENTS,
        SET_PRONOUNS,
        ADD_FEATURE,
        REMOVE_FEATURE,
        FEATURES_LIST,
        PAGE,  # talking across rooms, and presence (WHO is above)
        WHISPER,
        SEND_MESSAGE,  # messages, which the world keeps in each player's inbox
        REPLY,
        SHOW_INBOX,
        READ_MESSAGES,
        DELETE_MESSAGES,
        REPORT_MESSAGE,
        AWAY,
        BACK,
        QUIT,
        HELP,
        ON_MOVE,
        CAME_ONLINE,
        WENT_OFFLINE,
    ),
    declarations={
        "pronouns": declare(
            "str", "Your pronouns, such as she, he, they, it or ze/zir/zir/zirs/zirself.", default="they"
        ),
        "connect_msg": declare("str", "What the others in the room see as you connect.", default=CONNECT_MSG),
        "disconnect_msg": declare(
            "str", "What the others in the room see as you disconnect.", default=DISCONNECT_MSG
        ),
    },
)

__all__ = ["NAME_MARKS", "NAME_MAX", "NAME_MIN", "NAME_RULES", "PLAYER", "RESERVED_NAMES"]
