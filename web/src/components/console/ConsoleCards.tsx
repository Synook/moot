// Console transcript cards and blocks: RoomCard, ExamineCard, PromptBlock, TermsGate, Choices, ViaTag.

import { Fragment, useContext, useState, type MouseEvent } from "react";
import { useEditorChunk } from "../../editorChunk";
import {
  englishList,
  errorText,
  IN_GUIDE_TAB,
  TERMS_PATH,
  type Choice,
  type Examined,
  type ObjId,
  type Prompt,
  type Ref,
  type Room,
  type RoomPlayer,
  type Via,
} from "../../moot";
import { StatusDot } from "../common/StatusDot";
import { ObjChip, OpenObject } from "../objects/ObjChip";
import styles from "./Console.module.css";
import { article, askerLabel, GATE_HINT, GATE_REFUSED, inRoom, viaLabel, viaRoom } from "./consoleFormat";

/**
 * Tag showing which object(s) forwarded a console block, positioned at the end of the last line.
 * Placed as the block's first child so screen readers announce it before the block text; `data-via`
 * reserves inline space so text never overlaps it.
 */
export function ViaTag({ via }: { via: Via }) {
  const label = viaLabel(via);
  const all = viaLabel(via, true);
  if (label === all) {
    return (
      <>
        <span className={styles.via}>{label}</span>
        <span className="visually-hidden">: </span>
      </>
    );
  }
  return (
    <>
      <span className={styles.via} title={all}>
        <span aria-hidden="true">{label}</span>
        <span className="visually-hidden">{all}</span>
      </span>
      <span className="visually-hidden">: </span>
    </>
  );
}

/**
 * Button group for disambiguation choices; appends `#id` when multiple choices share a name.
 */
export function Choices({
  choices,
  onChoose,
}: {
  choices: readonly Choice[];
  onChoose: (c: Choice, e: MouseEvent<HTMLElement>) => void;
}) {
  const same = (c: Choice) => choices.filter((o) => o.name.trim().toLowerCase() === c.name.trim().toLowerCase());
  return (
    <div className={styles.choices} role="group" aria-label="Choices">
      {choices.map((choice) => (
        <button key={choice.id} type="button" className={styles.choice} onClick={(e) => onChoose(choice, e)}>
          {choice.name}
          {same(choice).length > 1 && (
            <>
              {" "}
              <span className={styles.number}>#{choice.id}</span>
            </>
          )}
        </button>
      ))}
    </div>
  );
}

/** Render Python code with lazy syntax highlighting once the editor chunk loads, falling back to plain text. */
export function Python({ code }: { code: string }) {
  const chunk = useEditorChunk(true);
  return chunk ? chunk.highlightPython(code) : code;
}

/**
 * Banner shown when updated terms must be accepted; only `@quit`, `@abort`, and `help` are allowed until accepted.
 */
export function TermsGate({
  text,
  hintId,
  refused,
  onAccept,
}: {
  text: string;
  hintId: string;
  /** True after a blocked command was attempted while the gate is active. */
  refused: boolean;
  onAccept: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function accept() {
    setBusy(true);
    setProblem(null);
    try {
      await onAccept();
    } catch (error) {
      setProblem(`Not accepted: ${errorText(error)}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className={styles.gate} aria-label="Accept the terms">
      <p className={styles.gateText}>{text}</p>
      <p className={styles.gateActions}>
        <a href={TERMS_PATH} {...IN_GUIDE_TAB}>
          Read them
        </a>
        <button type="button" className={`button primary${busy ? " busy" : ""}`} disabled={busy} onClick={accept}>
          Accept
        </button>
      </p>
      <p id={hintId} className={styles.gateHint} data-refused={refused} role="status">
        {refused ? GATE_REFUSED : GATE_HINT}
      </p>
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </section>
  );
}

/** Active question prompt rendered above the command line, including optional choice buttons. */
export function PromptBlock({
  prompt,
  player,
  sets,
  onChoose,
}: {
  prompt: Prompt;
  player?: ObjId;
  sets: readonly ObjId[];
  onChoose: (c: Choice, e: MouseEvent<HTMLElement>) => void;
}) {
  const asker = askerLabel(prompt, player, sets);
  return (
    <section className={styles.question} aria-label="Question" aria-live="polite">
      {asker && <p className={styles.asker}>{asker}</p>}
      <p className={styles.questionText}>{prompt.text}</p>
      {prompt.choices && <Choices choices={prompt.choices} onChoose={onChoose} />}
    </section>
  );
}


function End({ room, none }: { room: Ref | null; none: string }) {
  return room ? <ObjChip id={room.id} name={room.name} compact /> : <>{none}</>;
}

/**
 * Card for `@examine` output with metadata chips, quoted description, commands, and an Objects-pane link.
 * The description is rendered in a blockquote so arbitrary object text cannot spoof card metadata.
 */
export function ExamineCard({ thing }: { thing: Examined }) {
  const open = useContext(OpenObject);
  const { parent, owner, location, leads } = thing;
  return (
    <section className={styles.examine} aria-label={`${thing.name} (#${thing.id})`}>
      <h2 className={styles.roomName}>
        {thing.name} <span className={styles.number}>#{thing.id}</span>
      </h2>
      <ul className={styles.facts}>
        {parent ? (
          <li>
            {article(parent.name)} <ObjChip id={parent.id} name={parent.name} compact />
          </li>
        ) : (
          <li>made from nothing</li>
        )}
        {thing.fertile && <li className={styles.fertile}>fertile</li>}
        {owner && (
          <li>
            owned by <ObjChip id={owner.id} name={owner.name} compact />
          </li>
        )}
        {location ? (
          <li>
            in <ObjChip id={location.id} name={location.name} compact />
          </li>
        ) : (
          !leads && <li>nowhere</li>
        )}
        {leads && (
          <li>
            leads from <End room={leads.from} none="no room" /> to <End room={leads.to} none="nowhere" />
          </li>
        )}
        {thing.pronouns && <li>pronouns {thing.pronouns}</li>}
      </ul>
      {thing.description && (
        <blockquote className={styles.quote} aria-label="Description">
          <p>{thing.description}</p>
        </blockquote>
      )}
      {thing.commands.length > 0 && (
        <ul className={styles.commands} aria-label={`Commands of ${thing.name}`}>
          {thing.commands.map((c, i) => (
            <li key={`${c}-${i}`}>
              <code>{c}</code>
            </li>
          ))}
        </ul>
      )}
      {open && (
        <p className={styles.examineActions}>
          <button type="button" className="button" onClick={() => open(thing.id)}>
            Open in Objects
          </button>
        </p>
      )}
    </section>
  );
}

/**
 * Legacy room card for servers on core 25 (`room` events); core 26+ renders rooms from `Text` via `drawCard`.
 * Marks the player's current room with `data-live`, merges newer player statuses from location updates,
 * and places any `via` attribution tag on the final line.
 */
export function RoomCard({
  room,
  via,
  player,
  here,
  newer,
}: {
  room: Room;
  via?: Via;
  player?: ObjId;
  here: boolean;
  newer?: readonly RoomPlayer[];
}) {
  const { players, things } = inRoom(room, player);
  const status = (p: RoomPlayer) => newer?.find((q) => q.id === p.id)?.status ?? p.status;
  // Identify the final rendered section so `data-via` reserves space on its last line.
  const last = things.length > 0 ? "things" : players.length > 0 ? "players" : room.description ? "text" : "name";
  const end = (part: typeof last) => (part === last ? viaRoom(via) : {});
  return (
    <section
      className={styles.room}
      aria-label={via ? `${room.name}, ${viaLabel(via, true)}` : room.name}
      data-live={here}
    >
      {via && <ViaTag via={via} />}
      <h2 className={styles.roomName} {...end("name")}>
        {room.name}
      </h2>
      {room.description && (
        <p className={styles.roomText} {...end("text")}>
          {room.description}
        </p>
      )}
      {players.length > 0 && (
        // List other players in the room with their current presence dots.
        <p className={styles.roomText} {...end("players")}>
          {players.map((p, i) => (
            <Fragment key={`${p.id}-${i}`}>
              {i === 0 ? "" : i === players.length - 1 ? " and " : ", "}
              <span className={styles.person}>
                <StatusDot status={status(p)} />
                {p.name}
              </span>
            </Fragment>
          ))}
          {players.length === 1 ? " is" : " are"} here.
        </p>
      )}
      {things.length > 0 && (
        <p className={styles.roomText} {...end("things")}>
          You see {englishList(things.map((t) => t.name))} here.
        </p>
      )}
    </section>
  );
}
