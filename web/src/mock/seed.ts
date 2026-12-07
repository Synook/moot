// Initial mock world objects, core prototypes, declarations validation, and seed verb sources.

import {
  DECLARATIONS,
  DECLARED_TYPES,
  isDeclarableName,
  isDeclaredType,
  type DeclaredType,
  type ObjId,
  type Value,
} from "../moot";
import { at, type MockDeclared, type MockObject, type MockProp, type MockVerb } from "./types";

export const SYS = 0;
export const ROOT = 1;
export const MERLIN = 2;
export const ROOM = 3;
export const THING = 4;
export const PLAYER = 5;
export const FIRST_ROOM = 6;
export const ROCK = 7;
export const ALICE = 8;
export const CHATTERBOX = 9;
export const PET = 10;

/** Core object IDs protected when `coreLock` is enabled. */
export const CORE_OBJECTS: readonly ObjId[] = [SYS, ROOT, ROOM, THING, PLAYER];

const LOOK = `def look(thing=None):
    # The room, or a thing in it, as the player sees it.
    target = thing or this
    for line in target.describe():
        player.tell(line)
`;

const FUMBLE = `def fumble():
    # Pick up the rock, clumsily.
    player.tell("You reach for the rock...")
    raise ValueError("the rock slips through your fingers")
`;

const DESCRIBE = `def describe():
    return [this.name, this.description]
`;

const INVENTORY = `def inventory():
    player.tell("You are carrying nothing much.")
`;

// Prepositions and maximum nesting depth for container matching.
export const MOCK_WHERE = ["in", "inside", "on", "from"];
export const MOCK_NESTING = 3;

// Core player take/get/drop verbs with a `<things>` slot.
const TAKE_THINGS = `def take(things: list[Obj]):
    """Pick up something here, or several things."""
`;
const DROP_THINGS = `def drop(things: list[Obj]):
    """Put down something you carry, or several things."""
`;

// Core player `@` commands and builder `@recycle` offered in command autocomplete.
const EXAMINE = `def examine(thing: str):
    """Show what something is, whose it is and where."""
`;
export const RECYCLE = `def recycle_thing(thing: str):
    """Recycle something of yours for good."""
`;
const PAGE = `def page(person: Player, text: str):
    """Send someone a line wherever they are."""
`;
const PRONOUNS = `def set_pronouns(words: str | None = None):
    """Set the pronouns that messages use for you."""
`;
export const LOCK = `def lock_thing(key: str):
    """Lock something of yours with a key."""
`;
/** Core mail verb definitions installed by `addMessageCommands`. */
export const MESSAGE_VERBS: Record<string, [string, string[]]> = {
  send_message: [
    'def send_message(person: Player, text: str):\n    """Send someone a message, to read when they like."""\n',
    ["@send <person> <text...>"],
  ],
  reply: [
    'def reply(text: str):\n    """Send a message to whoever sent you the latest one."""\n',
    ["@reply <text...>"],
  ],
  show_inbox: ['def show_inbox():\n    """List your conversations, and how many messages are new."""\n', ["@inbox"]],
  read_messages: [
    'def read_messages(person: str | None = None):\n    """Read your messages with someone."""\n',
    ["@read", "@read <person>"],
  ],
};



export function verb(source: string, commands: string[], owner = MERLIN, perms = "rx"): MockVerb {
  return { source, commands, owner, perms, history: [{ version: 1, author: owner, saved_at: at(1), source }] };
}

export function prop(value: Value, owner = MERLIN, perms = "r"): MockProp {
  return { value, owner, perms, defines: true };
}

const HEAR = `def hear(text):
    # Answer a word it knows.
    for word, reply in this.replies.items():
        if word in text.lower():
            this.location.announce(this.name + ' says, "' + reply + '"')
`;

export const obj = (o: Partial<MockObject> & Pick<MockObject, "id" | "name">): MockObject => ({
  parent: ROOT,
  owner: MERLIN,
  location: null,
  fertile: false,
  wizard: false,
  props: {},
  verbs: {},
  ...o,
});

type Declaring = [name: string, type: DeclaredType, description: string, initial?: Value];

/**
 * Build prototype property declarations and initial `rc` properties.
 * Entries without an initial value declare an existing or inherited property with no gallery default.
 */
export function declaring(entries: Declaring[]): Pick<MockObject, "props" | "declares"> {
  const props: Record<string, MockProp> = {};
  const declares: MockDeclared[] = [];
  for (const [name, type, description, initial] of entries) {
    declares.push({ name, type, description, ...(initial === undefined ? {} : { default: initial }) });
    if (initial !== undefined) props[name] = prop(initial, MERLIN, "rc");
  }
  return { props, declares };
}

/** Standard take/drop message declarations inherited by things. */
const MESSAGES: Declaring[] = [
  ["take_msg", "str", "What someone who picks it up is told.", "You take {thing}."],
  ["otake_msg", "str", "What the others in the room see as someone picks it up.", "{name} takes {thing}."],
  ["drop_msg", "str", "What someone who puts it down is told.", "You drop {thing}."],
  ["odrop_msg", "str", "What the others in the room see as someone puts it down.", "{name} drops {thing}."],
];

/** Gallery prototypes created after Alice so earlier object IDs stay stable. */
export function prototypes(): MockObject[] {
  // Chatterbox declares its inherited name, description, and take/drop messages.
  const chatterbox = declaring([
    ["name", "str", "What everyone calls it, such as a brass lamp."],
    ["description", "text", "What someone sees when they look at it."],
    ...MESSAGES,
    ["greeting", "str", "What it says to whoever arrives.", "Hello!"],
    ["replies", "dict", "The words it listens for, each with what it says back.", { hello: "Hello to you too." }],
  ]);
  const pet = declaring([
    ["sound", "str", "What it does when it is petted.", "purrs"],
    ["story", "text", "Its story, for whoever looks at it.", ""],
    ["lives", "int", "How many lives it has left.", 9],
    ["speed", "float", "How fast it runs, in metres a second.", 1.5],
    ["friendly", "bool", "Whether it lets strangers pet it.", true],
    ["tricks", "list", "The tricks it knows, in the order it shows them.", ["sit"]],
    ["treats", "dict", "How much it likes each treat, out of 5.", { fish: 5 }],
    ["home", "obj", "Where it goes to sleep.", { __obj__: FIRST_ROOM }],
  ]);
  return [
    obj({
      id: CHATTERBOX,
      name: "Generic Chatterbox",
      parent: THING,
      fertile: true,
      gallery: true,
      props: {
        description: { ...prop("Something that answers when it hears a word it knows."), defines: false },
        ...chatterbox.props,
      },
      declares: chatterbox.declares,
      verbs: { hear: verb(HEAR, []) },
    }),
    obj({
      id: PET,
      name: "Generic Pet",
      parent: THING,
      fertile: true,
      gallery: true,
      props: {
        description: { ...prop("A small animal, which follows whoever feeds it."), defines: false },
        ...pet.props,
        key: prop(null, MERLIN, "rc"), // Lock key: null, an object ref, or a list of object refs.
      },
      declares: pet.declares,
      verbs: { lock_thing: verb(LOCK, ["@lock <this> with <key>"]) },
    }),
  ];
}

/** Property name storing prototype property declarations. */
export { DECLARATIONS };

/** Expected-type descriptions used in declaration validation errors. */
export const TAKES: Record<DeclaredType, string> = {
  str: "a str",
  text: "text, a str",
  int: "a whole number",
  float: "a number",
  bool: "true or false",
  list: "a list",
  dict: "a dict",
  obj: 'an object, as {"__obj__": N} or "#N", or null for none',
};

/** Return the server-style type label for a value ("a str", "an int", "an object"). */
export function kindName(value: unknown): string {
  if (value === null) return "null";
  if (mockFits("obj", value)) return "an object";
  if (Array.isArray(value)) return "a list";
  if (typeof value === "number") return Number.isInteger(value) ? "an int" : "a float";
  return { string: "a str", boolean: "a bool", object: "a dict" }[typeof value as string] ?? `a ${typeof value}`;
}

/** Format a name as a single-quoted Python string literal. */
const repr = (name: string) => `'${name}'`;

/**
 * Validate a `declarations` property value matching server `check_declarations`.
 * Returns an error message or `null` if valid.
 */
export function declarationsProblem(value: unknown): string | null {
  const record = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
  if (!record(value) || mockFits("obj", value)) return "declarations are a dict of property names to declarations";
  for (const [name, d] of Object.entries(value)) {
    if (!isDeclarableName(name)) return `a declared property's name is a Python identifier, not ${repr(name)}`;
    if (!record(d) || !Object.keys(d).every((k) => ["type", "description", "default"].includes(k)))
      return `${repr(name)} is declared as a dict of 'type', 'description' and 'default'`;
    if (!isDeclaredType(d.type)) return `${repr(name)} is declared with a type, one of ${DECLARED_TYPES.join(", ")}`;
    if ("description" in d && typeof d.description !== "string")
      return `${repr(name)} is declared with a description that is a str`;
    if ("default" in d && !mockFits(d.type, d.default))
      return `${repr(name)} takes ${TAKES[d.type]}, not ${kindName(d.default)}`;
  }
  return null;
}

/** Return whether `value` satisfies the declared property `type`. */
export function mockFits(type: DeclaredType, value: unknown): boolean {
  const record = typeof value === "object" && value !== null && !Array.isArray(value);
  const isObj = record && Object.keys(value).length === 1 && Number.isInteger((value as { __obj__?: unknown }).__obj__);
  switch (type) {
    case "str":
    case "text":
      return typeof value === "string";
    case "int":
      return Number.isInteger(value);
    case "float":
      return typeof value === "number" && Number.isFinite(value);
    case "bool":
      return typeof value === "boolean";
    case "list":
      return Array.isArray(value);
    case "dict":
      return record && !isObj;
    case "obj":
      return isObj || value === null; // null means no object.
  }
}

export function seed(): MockObject[] {
  const look = verb(LOOK, ["l*ook", "l*ook [at|in|on] <thing>"]);
  look.history.unshift({
    version: 0,
    author: MERLIN,
    saved_at: at(0),
    source: "def look():\n    player.tell(this.name)\n",
  });
  look.history = look.history.map((h, i) => ({ ...h, version: i + 1 }));
  return [
    obj({
      id: SYS,
      name: "System Object",
      // Core prototype references on sys (generic exit is added when created).
      props: {
        start_room: prop({ __obj__: FIRST_ROOM }),
        room: prop({ __obj__: ROOM }),
        thing: prop({ __obj__: THING }),
        player: prop({ __obj__: PLAYER }),
      },
    }),
    obj({
      id: ROOT,
      name: "Root Class",
      parent: null,
      fertile: true,
      props: { description: prop(""), aliases: prop([], MERLIN, "rc") },
      verbs: { describe: verb(DESCRIBE, []) },
    }),
    obj({ id: MERLIN, name: "Merlin", parent: PLAYER, location: FIRST_ROOM, wizard: true }),
    // Room exits are wizard-owned and updated via exit connection helpers, not direct writes.
    obj({ id: ROOM, name: "Generic Room", fertile: true, props: { exits: prop([]) }, verbs: { look } }),
    obj({ id: THING, name: "Generic Thing", fertile: true, props: { weight: prop(1, MERLIN, "rc") } }),
    obj({
      id: PLAYER,
      name: "Generic Player",
      fertile: true,
      // Player-writable (`rc`) pronouns and features properties.
      props: { pronouns: prop("they", MERLIN, "rc"), features: prop([], MERLIN, "rc") },
      verbs: {
        inventory: verb(INVENTORY, ["i", "inv*entory"]),
        take: verb(TAKE_THINGS, ["take <things>", "get <things>"]),
        drop: verb(DROP_THINGS, ["drop <things>"]),
        examine: verb(EXAMINE, ["@exam*ine <thing>"]),
        set_pronouns: verb(PRONOUNS, ["@pronouns", "@pronouns <words...>"]),
        page: verb(PAGE, ["page <person> <text...>"]),
      },
    }),
    obj({
      id: FIRST_ROOM,
      name: "The First Room",
      parent: ROOM,
      props: { description: { ...prop("A bare room. Anyone can @dig an exit from it."), defines: false } },
      verbs: { fumble: verb(FUMBLE, ["fumble"]) },
    }),
    obj({
      id: ROCK,
      name: "a grey rock",
      parent: THING,
      location: FIRST_ROOM,
      props: { weight: { ...prop(3, MERLIN, "rc"), defines: false }, note: prop("Smooth.", MERLIN, "rw") },
    }),
  ];
}
