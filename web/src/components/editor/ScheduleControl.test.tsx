import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ALICE, CHATTERBOX, MERLIN, ROOM, THING, type MockServer } from "../../mock/server";
import { untilLabel, whenLabel } from "../../moot";
import { codeView, make, mockServer, sent, withoutRoutes } from "../../test/helpers";
import {
  childrenNote,
  DUE_AFTER,
  everyLabel,
  ScheduleControl,
  scheduleLabel,
  schedulesOn,
  seesSchedule,
} from "./ScheduleControl";
import { VerbEditor } from "./VerbEditor";

/** Renders VerbEditor for the given verb with optional viewer and wizard flags. */
const open = (object: number, verb: string, viewer?: number, wizard?: boolean) =>
  render(<VerbEditor target={{ object, verb, seq: 1 }} viewer={viewer} wizard={wizard} />);
const schedule = () => screen.findByRole("region", { name: "Schedule" });
const path = (object: number, verb: string) => `/api/objects/${object}/verbs/${verb}/schedule`;
/** Adds a `stretch` verb to Alice so it matches mock task 25 (a paused cron schedule). */
const stretch = (server: MockServer) => {
  server.obj(ALICE).verbs.stretch = { ...server.obj(CHATTERBOX).verbs.hear, owner: ALICE };
};

describe("ScheduleControl, in the verb editor", () => {
  it("shows how often a verb runs, and when next", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    open(CHATTERBOX, "hear");
    const region = await schedule();
    const next = new Date(server.tasks.find((t) => t.id === 23)!.at!).toISOString();
    await waitFor(() =>
      expect(region.textContent).toBe(
        `Scheduleevery 1 h · next run ${untilLabel(next)} (${whenLabel(next)})ChangeRemove`,
      ),
    );
    expect(sent(server, "GET", path(CHATTERBOX, "hear"))).not.toHaveLength(0);
  });

  it("schedules a verb every so many seconds, with PUT {every}", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    open(ROOM, "look");
    await codeView(); // wait for CodeMirror to mount and take initial focus before typing into the form
    const region = await schedule();
    expect(within(region).getByText("Not scheduled.")).toBeDefined();
    await userEvent.click(within(region).getByRole("button", { name: "Schedule…" }));
    const form = within(region).getByRole("form", { name: `Schedule of #${ROOM}.look` });
    expect(within(form).getByRole("radio", { name: "Every so many seconds" })).toHaveProperty("checked", true);
    await userEvent.click(within(form).getByRole("button", { name: "Save schedule" }));
    expect(within(region).getByRole("alert").textContent).toBe("Enter a whole number of seconds, 1 or more.");
    await userEvent.type(within(form).getByRole("spinbutton", { name: "Seconds between runs" }), "90{Enter}");
    await waitFor(() => expect(region.textContent).toMatch(/^Scheduleevery 90 s · next run in 2 min \(/));
    expect(sent(server, "PUT", path(ROOM, "look")).map((r) => r.body)).toEqual([{ every: 90 }]);
    expect(within(region).queryByRole("form")).toBeNull();
  });

  it("schedules a verb by a cron expression, with PUT {cron}, and says why the server would not", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    open(CHATTERBOX, "hear");
    await codeView();
    const region = await schedule();
    await userEvent.click(await within(region).findByRole("button", { name: "Change" }));
    const form = within(region).getByRole("form", { name: `Schedule of #${CHATTERBOX}.hear` });
    expect(within(form).getByRole("spinbutton", { name: "Seconds between runs" })).toHaveProperty("value", "3600");
    await userEvent.type(within(form).getByRole("textbox", { name: "Cron expression" }), "every day");
    expect(within(form).getByRole("radio", { name: "By a cron expression" })).toHaveProperty("checked", true);
    await userEvent.click(within(form).getByRole("button", { name: "Save schedule" }));
    expect((await within(region).findByRole("alert")).textContent).toBe(
      "Not scheduled: A cron expression has five fields, such as */5 * * * *.",
    );
    await userEvent.clear(within(form).getByRole("textbox", { name: "Cron expression" }));
    await userEvent.type(within(form).getByRole("textbox", { name: "Cron expression" }), "*/5 * * * *{Enter}");
    await waitFor(() => expect(region.textContent).toMatch(/^Schedulecron \*\/5 \* \* \* \* · next run in /));
    expect(sent(server, "PUT", path(CHATTERBOX, "hear")).map((r) => r.body)).toEqual([
      { cron: "every day" },
      { cron: "*/5 * * * *" },
    ]);
  });

  it("removes a schedule with DELETE, once the player says so", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    open(CHATTERBOX, "hear");
    const region = await schedule();
    await userEvent.click(await within(region).findByRole("button", { name: "Remove" }));
    expect(confirm).toHaveBeenCalledWith(
      `Remove the schedule of #${CHATTERBOX}.hear? It won't run again until you schedule it.`,
    );
    expect(sent(server, "DELETE", path(CHATTERBOX, "hear"))).toHaveLength(0);
    confirm.mockReturnValue(true);
    await userEvent.click(within(region).getByRole("button", { name: "Remove" }));
    expect(await within(region).findByText("Not scheduled.")).toBeDefined();
    expect(sent(server, "DELETE", path(CHATTERBOX, "hear"))).toHaveLength(1);
    expect(server.tasks.some((t) => t.id === 23)).toBe(false);
  });

  it("is not there, nor asked for, on another's verb for a player who is no wizard, who may read it", async () => {
    const server = mockServer({ loggedIn: "alice" });
    open(CHATTERBOX, "hear", ALICE, false);
    await codeView();
    expect(screen.getByText("read-only")).toBeDefined();
    await new Promise((done) => setTimeout(done, 20));
    expect(screen.queryByRole("region", { name: "Schedule" })).toBeNull();
    expect(sent(server, "GET", path(CHATTERBOX, "hear"))).toHaveLength(0);
  });

  it("is there for the player's own verb, and for another's to a wizard", async () => {
    const alice = mockServer({ loggedIn: "alice" });
    stretch(alice);
    const own = open(ALICE, "stretch", ALICE, false);
    const hers = await schedule();
    await waitFor(() => expect(hers.textContent).toBe("Schedulecron */10 * * * * · pausedResumeChangeRemove"));
    expect(sent(alice, "GET", path(ALICE, "stretch"))).not.toHaveLength(0);
    own.unmount();

    const merlin = mockServer({ loggedIn: "merlin" });
    stretch(merlin);
    open(ALICE, "stretch", MERLIN, true);
    const anyone = await schedule();
    await waitFor(() => expect(anyone.textContent).toBe("Schedulecron */10 * * * * · pausedResumeChangeRemove"));
    expect(sent(merlin, "GET", path(ALICE, "stretch"))).not.toHaveLength(0);
  });

  it("is not there when the server refuses it after all, with nothing said of it", async () => {
    // Alice receives 403 for Merlin's verb schedule.
    const server = mockServer({ loggedIn: "alice" });
    render(<ScheduleControl object={CHATTERBOX} verb="hear" editable={false} />);
    await waitFor(() => expect(sent(server, "GET", path(CHATTERBOX, "hear"))).not.toHaveLength(0));
    await new Promise((done) => setTimeout(done, 20));
    expect(screen.queryByRole("region", { name: "Schedule" })).toBeNull();
    expect(document.body.textContent).toBe("");
  });

  it("is the verb's owner's to see, a wizard's, and whoever may change it", () => {
    const verb = { owner: { id: ALICE, name: "Alice" }, editable: false };
    expect(seesSchedule(verb, ALICE, false)).toBe(true);
    expect(seesSchedule(verb, MERLIN, true)).toBe(true);
    expect(seesSchedule(verb, MERLIN, false)).toBe(false);
    expect(seesSchedule(verb)).toBe(false);
    expect(seesSchedule({ ...verb, editable: true })).toBe(true);
    expect(seesSchedule({ owner: ALICE, editable: false }, ALICE)).toBe(true);
  });

  it("is not there on a server with no schedules", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    withoutRoutes(server, /\/schedule$/);
    open(CHATTERBOX, "hear");
    await codeView();
    await waitFor(() => expect(sent(server, "GET", path(CHATTERBOX, "hear"))).not.toHaveLength(0));
    await new Promise((done) => setTimeout(done, 20));
    expect(screen.queryByRole("region", { name: "Schedule" })).toBeNull();
  });

  it("is not there for a verb not saved yet, and is once it is", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    render(<VerbEditor target={{ object: ROOM, verb: "wave", isNew: true, seq: 1 }} />);
    await codeView();
    expect(screen.queryByRole("region", { name: "Schedule" })).toBeNull();
    expect(sent(server, "GET", path(ROOM, "wave"))).toHaveLength(0);
    await userEvent.click(screen.getByRole("button", { name: /^Save verb/ }));
    expect(await within(await schedule()).findByText("Not scheduled.")).toBeDefined();
  });

  it("says, of a verb on what things are made from, that the Tasks pane lists your schedules on them", async () => {
    // The Tasks pane lists only the viewer's tasks, not other players' schedules on derived objects.
    const server = mockServer({ loggedIn: "alice" });
    const monster = make(server, { parent: THING, name: "a generic monster", where: "inventory" });
    server.obj(monster.id).verbs.fight_back = { ...server.obj(CHATTERBOX).verbs.hear, owner: ALICE };
    const note = `The Tasks pane lists your schedules on what is made from #${monster.id}.`;
    expect(childrenNote(monster.id)).toBe(note);

    // No derived children yet, so only the object's own schedule status is shown.
    const alone = open(monster.id, "fight_back", ALICE, false);
    const before = await schedule();
    expect(await within(before).findByText("Not scheduled.")).toBeDefined();
    await waitFor(() => expect(sent(server, "GET", `/api/objects/${monster.id}`)).not.toHaveLength(0));
    await new Promise((done) => setTimeout(done, 20));
    expect(within(before).queryByText(/Tasks pane/)).toBeNull();
    alone.unmount();

    // Once a child object exists, show the hint pointing to the Tasks pane.
    make(server, { parent: monster.id, name: "a snarling goblin", where: "here" });
    open(monster.id, "fight_back", ALICE, false);
    const after = await schedule();
    expect(await within(after).findByText(note)).toBeDefined();
    expect(within(after).getByText("Not scheduled.")).toBeDefined();
  });

  it("says how often in the unit that reads best", () => {
    expect([1, 90, 120, 3600, 5400, 7200].map(everyLabel)).toEqual([
      "every 1 s",
      "every 90 s",
      "every 2 min",
      "every 1 h",
      "every 90 min",
      "every 2 h",
    ]);
  });
});

describe("ScheduleControl, of a thing that inherits the verb", () => {
  /** Creates a parrot owned by Alice inheriting Merlin's executable `hear` verb from CHATTERBOX. */
  const parrot = (server: MockServer) => make(server, { parent: CHATTERBOX, name: "a parrot", where: "inventory" }).id;
  const openOn = (on: number) =>
    render(<VerbEditor target={{ object: CHATTERBOX, verb: "hear", on, seq: 1 }} viewer={ALICE} wizard={false} />);

  it("shows and sets the thing's schedule, opened from its view, and says whose it is", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const id = parrot(server);
    openOn(id);
    await codeView();
    expect(screen.getByText("read-only")).toBeDefined(); // verb definition remains read-only (owned by Merlin)
    const region = await screen.findByRole("region", { name: `Schedule on #${id}` });
    expect(await within(region).findByText("Not scheduled.")).toBeDefined();
    expect(within(region).getByText(scheduleLabel(id, true)).textContent).toBe(`Schedule on #${id}`);
    expect(sent(server, "GET", path(CHATTERBOX, "hear"))).toHaveLength(0); // queries the instance, not the prototype
    await userEvent.click(within(region).getByRole("button", { name: "Schedule…" }));
    const form = within(region).getByRole("form", { name: `Schedule of #${id}.hear` });
    await userEvent.type(within(form).getByRole("spinbutton", { name: "Seconds between runs" }), "90{Enter}");
    await waitFor(() => expect(region.textContent).toMatch(`Schedule on #${id}every 90 s · next run in 2 min (`));
    expect(sent(server, "PUT", path(id, "hear")).map((r) => r.body)).toEqual([{ every: 90 }]);
    expect(server.tasks.find((t) => t.object === id)?.owner).toBe(ALICE);
  });

  it("is not there where the server refuses the thing's, with nothing said of it", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const id = parrot(server);
    server.obj(id).owner = MERLIN; // Alice no longer owns the instance, so she cannot schedule Merlin's verb on it
    openOn(id);
    await codeView();
    await waitFor(() => expect(sent(server, "GET", path(id, "hear"))).not.toHaveLength(0));
    await new Promise((done) => setTimeout(done, 20));
    expect(screen.queryByRole("region", { name: /^Schedule/ })).toBeNull();
  });

  it("is the verb's owner's to set, a wizard's, or the thing's owner's where the verb has x", () => {
    const verb = { owner: { id: MERLIN, name: "Merlin" }, perms: "rx" };
    expect(schedulesOn(verb, ALICE, ALICE, false)).toBe(true);
    expect(schedulesOn({ ...verb, perms: "r" }, ALICE, ALICE, false)).toBe(false);
    expect(schedulesOn(verb, MERLIN, ALICE, false)).toBe(false);
    expect(schedulesOn({ ...verb, perms: "r" }, ALICE, MERLIN, false)).toBe(true); // verb owner
    expect(schedulesOn({ ...verb, perms: "" }, MERLIN, ALICE, true)).toBe(true); // wizard
  });
});

describe("ScheduleControl, kept current", () => {
  const hear = path(CHATTERBOX, "hear");

  it("asks again while shown, and shows a schedule the server paused, with Resume, without a reload", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    render(<ScheduleControl object={CHATTERBOX} verb="hear" editable interval={30} />);
    const region = await schedule();
    await within(region).findByText(/next run in 1 h/);
    const task = server.tasks.find((t) => t.id === 23)!;
    task.enabled = false; // simulate server auto-pausing the task after consecutive failures
    await waitFor(() => expect(region.textContent).toBe("Scheduleevery 1 h · pausedResumeChangeRemove"));
    expect(sent(server, "GET", hear).length).toBeGreaterThan(1);
    // Resuming re-submits the existing hourly interval.
    await userEvent.click(within(region).getByRole("button", { name: "Resume" }));
    await waitFor(() => expect(region.textContent).toMatch(/^Scheduleevery 1 h · next run in 1 h \(.*\)ChangeRemove$/));
    expect(sent(server, "PUT", hear).map((r) => r.body)).toEqual([{ every: 3600 }]);
    expect(task.enabled).toBe(true);
  });

  it("resumes a schedule by a cron expression with the same expression", async () => {
    const server = mockServer({ loggedIn: "alice" });
    stretch(server);
    open(ALICE, "stretch", ALICE, false);
    const region = await schedule();
    await userEvent.click(await within(region).findByRole("button", { name: "Resume" }));
    await waitFor(() => expect(region.textContent).toMatch(/^Schedulecron \*\/10 \* \* \* \* · next run in /));
    expect(sent(server, "PUT", path(ALICE, "stretch")).map((r) => r.body)).toEqual([{ cron: "*/10 * * * *" }]);
    expect(within(region).queryByRole("button", { name: "Resume" })).toBeNull();
  });

  it("says why it was not resumed", async () => {
    const server = mockServer({ loggedIn: "alice" });
    stretch(server);
    open(ALICE, "stretch", ALICE, false);
    const region = await schedule();
    const resume = await within(region).findByRole("button", { name: "Resume" });
    server.obj(ALICE).verbs.stretch.owner = MERLIN; // revoke Alice's permission to schedule the verb
    server.obj(ALICE).verbs.stretch.perms = "r";
    await userEvent.click(resume);
    expect((await within(region).findByRole("alert")).textContent).toBe("Not resumed: You can't schedule that verb.");
  });

  it("asks again right after its next run comes due", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const task = server.tasks.find((t) => t.id === 23)!;
    task.at = Date.now() + 50;
    render(<ScheduleControl object={CHATTERBOX} verb="hear" editable interval={600_000} />);
    const region = await schedule();
    await within(region).findByText(/next run (in \d+ s|due now)/);
    const asked = sent(server, "GET", hear).length; // initial fetch count (may be 2 under React StrictMode)
    task.at = Date.now() + 3_600_000; // simulate the server running the task and advancing its next run
    const again = { timeout: DUE_AFTER + 2000 };
    await waitFor(() => expect(sent(server, "GET", hear)).toHaveLength(asked + 1), again);
    expect(await within(region).findByText(/next run in 1 h/)).toBeDefined();
  });

  it("asks no more once the server refuses it, which the browser's console would log each time", async () => {
    const server = mockServer({ loggedIn: "alice" }); // Alice receives 403 for Merlin's verb schedule
    render(<ScheduleControl object={CHATTERBOX} verb="hear" editable={false} interval={30} />);
    await waitFor(() => expect(sent(server, "GET", hear)).not.toHaveLength(0));
    await new Promise((done) => setTimeout(done, 60));
    const asked = sent(server, "GET", hear).length;
    expect(asked).toBeLessThanOrEqual(2); // initial fetch (up to 2 under React StrictMode)
    await new Promise((done) => setTimeout(done, 150));
    expect(sent(server, "GET", hear)).toHaveLength(asked);
  });

  it("asks nothing while it is not shown, nor while the page is hidden, and asks as it is shown", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    let hidden = false;
    Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
    try {
      const control = (active: boolean) => (
        <ScheduleControl object={CHATTERBOX} verb="hear" editable active={active} interval={30} />
      );
      const { rerender } = render(control(false));
      await new Promise((done) => setTimeout(done, 100));
      expect(sent(server, "GET", hear)).toHaveLength(0);
      hidden = true;
      rerender(control(true));
      await schedule(); // fetches immediately when activated
      await new Promise((done) => setTimeout(done, 100));
      expect(sent(server, "GET", hear)).toHaveLength(1); // does not poll while document is hidden
      hidden = false;
      await waitFor(() => expect(sent(server, "GET", hear).length).toBeGreaterThan(1));
      rerender(control(false));
      const asked = sent(server, "GET", hear).length;
      await new Promise((done) => setTimeout(done, 100));
      expect(sent(server, "GET", hear)).toHaveLength(asked);
    } finally {
      Reflect.deleteProperty(document, "hidden");
    }
  });
});
