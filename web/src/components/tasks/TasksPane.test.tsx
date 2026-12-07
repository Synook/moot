import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ALICE, CHATTERBOX, FIRST_ROOM, MERLIN, MOCK_PASSWORD, ROCK, type MockServer } from "../../mock/server";
import { make, mockServer, sent, withoutRoutes } from "../../test/helpers";
import { TasksPane } from "./TasksPane";

const pause = (ms: number) => new Promise((done) => setTimeout(done, ms));
const task = (id: number | string) => screen.findByRole("listitem", { name: `Task ${id}` });
/** Finds the confirmation alertdialog for killing a task or removing a schedule. */
const asking = (name: string) => screen.findByRole("alertdialog", { name });

describe("TasksPane", () => {
  it("lists the player's tasks by kind, with when each runs next", async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<TasksPane active quota={{ used: 2, limit: 3 }} onOpenVerb={vi.fn()} />);
    const suspended = await screen.findByRole("region", { name: "Suspended (1)" });
    expect(within(suspended).getByRole("listitem").textContent).toBe(
      `#${ALICE}.nap on AliceRuns: when it is wokenTask 24, owned by Alice (#${ALICE})Kill`,
    );
    const scheduled = screen.getByRole("region", { name: "Scheduled (1)" });
    expect(within(scheduled).getByRole("listitem").textContent).toBe(
      `#${ALICE}.stretch on AliceNext run: pausedTask 25, owned by Alice (#${ALICE}), failed 2 timesResumeRemove`,
    );
    expect(screen.queryByRole("region", { name: /^Forked/ })).toBeNull();
    expect(screen.getByText("2 of 3 tasks")).toBeDefined();
    // Regular players see only their own tasks, with no owner filter or admin usage table.
    expect(screen.queryByRole("combobox", { name: "Owner" })).toBeNull();
    expect(screen.queryByRole("region", { name: /^Usage/ })).toBeNull();
    expect(screen.queryByText(/^You see /)).toBeNull();
    expect(sent(server, "GET", "/api/admin/usage")).toHaveLength(0);
  });

  it("says how long until each runs, and lists everyone's for a wizard", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<TasksPane active onOpenVerb={vi.fn()} />);
    expect((await screen.findAllByRole("region")).map((r) => r.getAttribute("aria-labelledby"))).toEqual([
      "tasks-suspended",
      "tasks-forked",
      "tasks-schedule",
    ]);
    expect((await task(21)).textContent).toMatch(
      new RegExp(`^#${FIRST_ROOM}.fumble on The First RoomRuns: in [12] min \\(`),
    );
    expect((await task(22)).textContent).toMatch(new RegExp(`^#${ROCK}.describe on a grey rockRuns: in \\d+ s \\(`));
    expect((await task(23)).textContent).toMatch(
      new RegExp(`^#${CHATTERBOX}.hear on Generic ChatterboxNext run: in 1 h \\(`),
    );
    expect(within(await task(23)).getByRole("button", { name: "Remove task 23" })).toBeDefined();
  });

  it("names its Refresh for what it refreshes", async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<TasksPane active onOpenVerb={vi.fn()} />);
    await task(24);
    const asked = sent(server, "GET", "/api/tasks").length;
    const refresh = screen.getByRole("button", { name: "Refresh tasks" });
    expect([refresh.querySelector("svg")?.dataset.icon, refresh.title]).toEqual(["refresh", "Ask again for the tasks"]);
    await userEvent.click(refresh);
    await waitFor(() => expect(sent(server, "GET", "/api/tasks").length).toBeGreaterThan(asked));
  });

  it("kills a task, and removes a schedule, once the player says so in the app's dialog", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const native = vi.spyOn(window, "confirm");
    const onChanged = vi.fn();
    render(<TasksPane active onOpenVerb={vi.fn()} onChanged={onChanged} />);
    const kill = within(await task(24)).getByRole("button", { name: "Kill task 24" });
    expect(kill.getAttribute("aria-haspopup")).toBe("dialog");
    await userEvent.click(kill);
    let dialog = await asking(`Kill #${ALICE}.nap?`);
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.getAttribute("aria-describedby")).toBeTruthy();
    expect(within(dialog).getByText(`Alice (#${ALICE}) owns task 24. Killed, it won't run.`)).toBeDefined();
    // Focus starts on Cancel; Escape cancels and returns focus to the Kill button.
    expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "Cancel" }));
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(kill);
    await userEvent.click(kill);
    await userEvent.click(within(await asking(`Kill #${ALICE}.nap?`)).getByRole("button", { name: "Cancel" }));
    expect(sent(server, "DELETE", "/api/tasks/24")).toHaveLength(0);

    await userEvent.click(kill);
    await userEvent.click(within(await asking(`Kill #${ALICE}.nap?`)).getByRole("button", { name: "Kill" }));
    await waitFor(() => expect(screen.queryByRole("listitem", { name: "Task 24" })).toBeNull());
    expect(sent(server, "DELETE", "/api/tasks/24")).toHaveLength(1);
    expect(onChanged).toHaveBeenCalledOnce();

    await userEvent.click(screen.getByRole("button", { name: "Remove task 25" }));
    dialog = await asking(`Remove the schedule of #${ALICE}.stretch?`);
    expect(within(dialog).getByText(`Alice (#${ALICE}) owns it. It won't run again until it is scheduled.`)).toBeDefined();
    await userEvent.click(within(dialog).getByRole("button", { name: "Remove" }));
    expect(await screen.findByText("No tasks are waiting to run.")).toBeDefined();
    expect(server.tasks.filter((t) => t.owner === ALICE)).toEqual([]);
    expect(native).not.toHaveBeenCalled(); // Uses the in-app modal instead of `window.confirm`.
  });

  it("keeps the focus in its dialog, and a press around it cancels", async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<TasksPane active onOpenVerb={vi.fn()} />);
    await userEvent.click(within(await task(24)).getByRole("button", { name: "Kill task 24" }));
    const dialog = await asking(`Kill #${ALICE}.nap?`);
    const [kill, cancel] = within(dialog).getAllByRole("button");
    expect([kill.textContent, cancel.textContent]).toEqual(["Kill", "Cancel"]);
    await userEvent.tab();
    expect(document.activeElement).toBe(kill);
    await userEvent.tab({ shift: true });
    expect(document.activeElement).toBe(cancel);
    await userEvent.tab({ shift: true });
    expect(document.activeElement).toBe(kill);
    await userEvent.pointer({ keys: "[MouseLeft]", target: dialog.parentElement! }); // Backdrop click cancels.
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(sent(server, "DELETE", "/api/tasks/24")).toHaveLength(0);
  });

  it("says why a task was not killed", async () => {
    const server = mockServer({ loggedIn: "alice" });
    render(<TasksPane active onOpenVerb={vi.fn()} />);
    await task(24);
    server.tasks = server.tasks.filter((t) => t.id !== 24); // Simulate the task finishing before Kill arrives.
    await userEvent.click(screen.getByRole("button", { name: "Kill task 24" }));
    await userEvent.click(within(await asking(`Kill #${ALICE}.nap?`)).getByRole("button", { name: "Kill" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Could not kill task 24: There is no task 24.");
    await waitFor(() => expect(screen.queryByRole("listitem", { name: "Task 24" })).toBeNull());
  });

  it("opens the verb a task runs", async () => {
    mockServer({ loggedIn: "alice" });
    const onOpenVerb = vi.fn();
    render(<TasksPane active onOpenVerb={onOpenVerb} />);
    await userEvent.click(within(await task(24)).getByRole("button", { name: `#${ALICE}.nap` }));
    // When the verb is missing, falls back to the task's object so the editor can report the error.
    await waitFor(() => expect(onOpenVerb).toHaveBeenCalledWith({ object: ALICE, verb: "nap" }));
  });

  it("opens a schedule's verb where it is defined, with the schedule of the thing it is on", async () => {
    // Alice's parrot inherits `hear` from Merlin's chatterbox; schedule and forked task both target the parrot.
    const server = mockServer({ loggedIn: "alice" });
    const parrot = make(server, { parent: CHATTERBOX, name: "a red parrot", where: "inventory" }).id;
    const later = Date.now() + 90_000;
    const scheduled = `schedule-${parrot}-hear`;
    server.tasks.push(
      { id: scheduled, kind: "schedule", object: parrot, verb: "hear", owner: ALICE, at: later, every: 90 },
      { id: 26, kind: "forked", object: parrot, verb: "hear", owner: ALICE, at: later },
    );
    const onOpenVerb = vi.fn();
    render(<TasksPane active onOpenVerb={onOpenVerb} />);
    const open = async (id: string | number) =>
      userEvent.click(within(await task(id)).getByRole("button", { name: `#${parrot}.hear` }));
    await open(scheduled);
    await waitFor(() => expect(onOpenVerb).toHaveBeenCalledOnce());
    expect(onOpenVerb).toHaveBeenLastCalledWith({ object: CHATTERBOX, verb: "hear", on: parrot });
    // Non-schedule tasks open the defining verb without passing `on`.
    await open(26);
    await waitFor(() => expect(onOpenVerb).toHaveBeenCalledTimes(2));
    expect(onOpenVerb).toHaveBeenLastCalledWith({ object: CHATTERBOX, verb: "hear" });
  });

  it("keeps the list fresh while it is shown, and only then", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { rerender } = render(<TasksPane active={false} interval={40} onOpenVerb={vi.fn()} />);
    await pause(120);
    expect(sent(server, "GET", "/api/tasks")).toHaveLength(0);

    rerender(<TasksPane active interval={40} onOpenVerb={vi.fn()} />);
    await task(24);
    server.tasks.push({ id: 26, kind: "forked", object: ALICE, verb: "wave", owner: ALICE, at: Date.now() + 5000 });
    expect(await task(26)).toBeDefined();

    rerender(<TasksPane active={false} interval={40} onOpenVerb={vi.fn()} />);
    const asked = sent(server, "GET", "/api/tasks").length;
    await pause(120);
    expect(sent(server, "GET", "/api/tasks")).toHaveLength(asked);
  });

  it("says when the server lists no tasks", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) =>
      url.pathname === "/api/tasks" ? [404, { error: "Not found." }] : handle(method, url, body),
    );
    render(<TasksPane active onOpenVerb={vi.fn()} />);
    expect((await screen.findByRole("alert")).textContent).toBe("This server does not list tasks yet.");
  });
});

/** Creates Alice's parrot with a paused `hear` schedule (disabled after 3 failures). */
function pausedParrot(server: MockServer, how: { every: number } | { cron: string } = { every: 90 }) {
  const parrot = make(server, { parent: CHATTERBOX, name: "a red parrot", where: "inventory" }).id;
  const id = `schedule-${parrot}-hear`;
  server.tasks.push({
    id,
    kind: "schedule",
    object: parrot,
    verb: "hear",
    owner: ALICE,
    at: Date.now() + 90_000,
    enabled: false,
    failures: 3,
    ...how,
  });
  return { parrot, id };
}

describe("TasksPane, Resume", () => {
  it("schedules a paused schedule again as it was, every so many seconds, and the list follows", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { parrot, id } = pausedParrot(server);
    render(<TasksPane active onOpenVerb={vi.fn()} />);
    const row = await task(id);
    expect(row.textContent).toContain("Next run: paused");
    const resume = within(row).getByRole("button", { name: `Resume task ${id}` });
    expect([resume.textContent, resume.title]).toEqual(["Resume", "Schedule it again as it was"]);
    await userEvent.click(resume);
    await waitFor(() => expect(row.textContent).toMatch(/Next run: in (\d+ s|[12] min) \(/));
    expect(row.textContent).not.toMatch(/failed/);
    expect(within(row).queryByRole("button", { name: /^Resume/ })).toBeNull();
    expect(within(row).getByRole("button", { name: `Remove task ${id}` })).toBeDefined();
    expect(sent(server, "PUT", `/api/objects/${parrot}/verbs/hear/schedule`).map((r) => r.body)).toEqual([
      { every: 90 },
    ]);
    expect(server.tasks.find((t) => t.id === id)).toMatchObject({ enabled: true, failures: 0, owner: ALICE });
    await waitFor(() => expect(sent(server, "GET", "/api/tasks").length).toBeGreaterThan(1)); // Triggers task list refresh.
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("schedules one that ran by a cron expression again by it", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const { parrot, id } = pausedParrot(server, { cron: "*/10 * * * *" });
    render(<TasksPane active onOpenVerb={vi.fn()} />);
    const row = await task(id);
    await userEvent.click(within(row).getByRole("button", { name: `Resume task ${id}` }));
    await waitFor(() => expect(within(row).queryByRole("button", { name: /^Resume/ })).toBeNull());
    expect(sent(server, "PUT", `/api/objects/${parrot}/verbs/hear/schedule`).map((r) => r.body)).toEqual([
      { cron: "*/10 * * * *" },
    ]);
  });

  it("says why a schedule was not resumed, and keeps it paused", async () => {
    // Removing `x` permission from `hear` prevents Alice from rescheduling it on her parrot.
    const server = mockServer({ loggedIn: "alice" });
    const { id } = pausedParrot(server);
    server.obj(CHATTERBOX).verbs.hear.perms = "r";
    render(<TasksPane active onOpenVerb={vi.fn()} />);
    const row = await task(id);
    await userEvent.click(within(row).getByRole("button", { name: `Resume task ${id}` }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      `Could not resume task ${id}: You can't schedule that verb.`,
    );
    expect(row.textContent).toContain("Next run: paused");
    const again = within(row).getByRole("button", { name: `Resume task ${id}` }) as HTMLButtonElement;
    await waitFor(() => expect(again.disabled).toBe(false));
  });

  it("offers Resume on a paused schedule of the viewer's own alone, that says how it ran", async () => {
    // Wizards cannot resume another player's paused schedule (doing so would reassign ownership to them).
    const server = mockServer({ loggedIn: "merlin" });
    server.tasks.push({
      id: 27,
      kind: "schedule",
      object: CHATTERBOX,
      verb: "hear",
      owner: MERLIN,
      at: Date.now() + 60_000,
      enabled: false,
      failures: 3,
      every: 60,
    });
    render(<TasksPane active oversight="wizard" viewer={MERLIN} onOpenVerb={vi.fn()} />);
    expect(within(await task(27)).getByRole("button", { name: "Resume task 27" })).toBeDefined();
    expect(within(await task(25)).queryByRole("button", { name: /^Resume/ })).toBeNull(); // Owned by Alice.
    expect(within(await task(23)).queryByRole("button", { name: /^Resume/ })).toBeNull(); // Already active.
    expect(within(await task(21)).queryByRole("button", { name: /^Resume/ })).toBeNull(); // Not a schedule.
  });

  it("has no Resume from a server that does not say how a schedule runs", async () => {
    const server = mockServer({ loggedIn: "alice" });
    const handle = server.handle.bind(server);
    vi.spyOn(server, "handle").mockImplementation((method, url, body) => {
      const [status, found] = handle(method, url, body);
      if (url.pathname !== "/api/tasks") return [status, found];
      return [status, (found as object[]).map((t) => ({ ...t, every: undefined, cron: undefined }))];
    });
    render(<TasksPane active onOpenVerb={vi.fn()} />);
    expect((await task(25)).textContent).toContain("Next run: paused");
    expect(within(await task(25)).queryByRole("button", { name: /^Resume/ })).toBeNull();
  });
});

describe("TasksPane, for a wizard or an admin", () => {
  it("lists every player's tasks for a wizard, each with whose it is, and shows one owner's alone", async () => {
    mockServer({ loggedIn: "merlin" });
    render(<TasksPane active oversight="wizard" quota={{ used: 3, limit: 20 }} onOpenVerb={vi.fn()} />);
    expect(await screen.findByText("You see every player's tasks and can stop any of them.")).toBeDefined();
    expect((await task(24)).textContent).toContain(`Task 24, owned by Alice (#${ALICE})`);
    expect((await task(21)).textContent).toContain(`Task 21, owned by Merlin (#${MERLIN})`);
    expect(screen.getByText("You have 3 of 20 tasks")).toBeDefined(); // Clarifies that the quota count belongs to the viewer.

    const owner = screen.getByRole("combobox", { name: "Owner" });
    expect(within(owner).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Everyone",
      `Alice (#${ALICE})`,
      `Merlin (#${MERLIN})`,
    ]);
    await userEvent.selectOptions(owner, `Alice (#${ALICE})`);
    expect(screen.getAllByRole("listitem").map((i) => i.getAttribute("aria-label"))).toEqual(["Task 24", "Task 25"]);
    await userEvent.selectOptions(owner, "Everyone");
    expect(screen.getAllByRole("listitem")).toHaveLength(5);
  });

  it("kills another player's task, for a wizard, from the app's dialog", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    const native = vi.spyOn(window, "confirm");
    render(<TasksPane active oversight="wizard" onOpenVerb={vi.fn()} />);
    await userEvent.click(within(await task(24)).getByRole("button", { name: "Kill task 24" }));
    await userEvent.click(within(await asking(`Kill #${ALICE}.nap?`)).getByRole("button", { name: "Kill" }));
    await waitFor(() => expect(screen.queryByRole("listitem", { name: "Task 24" })).toBeNull());
    expect(sent(server, "DELETE", "/api/tasks/24")).toHaveLength(1);
    expect(server.tasks.some((t) => t.id === 24)).toBe(false);
    expect(native).not.toHaveBeenCalled();
  });

  it("lists, for an admin, the tasks of every player who is neither wizard nor admin, and stops them", async () => {
    const server = mockServer({ loggedIn: "alice" });
    server.grant(ALICE, "programmer", "admin");
    const bob = server.makePlayer("bob", "Bob", MOCK_PASSWORD).player;
    server.tasks.push({ id: 26, kind: "forked", object: bob, verb: "juggle", owner: bob, at: Date.now() + 60_000 });
    render(<TasksPane active oversight="admin" onOpenVerb={vi.fn()} />);
    expect(
      await screen.findByText("You see the tasks of every player who is not a wizard or an admin. You can stop them."),
    ).toBeDefined();
    expect((await task(26)).textContent).toContain(`owned by Bob (#${bob})`);
    expect(screen.getAllByRole("listitem").map((i) => i.getAttribute("aria-label"))).toEqual([
      "Task 24",
      "Task 26",
      "Task 25",
    ]); // Excludes wizard tasks.
    await userEvent.click(within(await task(26)).getByRole("button", { name: "Kill task 26" }));
    await userEvent.click(within(await asking(`Kill #${bob}.juggle?`)).getByRole("button", { name: "Kill" }));
    await waitFor(() => expect(screen.queryByRole("listitem", { name: "Task 26" })).toBeNull());
    expect(server.tasks.some((t) => t.id === 26)).toBe(false);
  });

  it("shows what each player connected uses of their quotas, the heaviest first, kept fresh", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    server.statuses.set(ALICE, "online");
    server.statuses.set(MERLIN, "idle");
    for (const id of [26, 27])
      server.tasks.push({ id, kind: "forked", object: ALICE, verb: "spin", owner: ALICE, at: Date.now() + 60_000 });
    render(<TasksPane active oversight="wizard" interval={40} onOpenVerb={vi.fn()} />);
    const usage = await screen.findByRole("region", { name: "Usage (2)" });
    const table = within(usage).getByRole("table", { name: "Usage of each player connected" });
    const rows = () =>
      within(table)
        .getAllByRole("row")
        .map((r) => [...r.children].map((c) => c.textContent));
    expect(rows().slice(0, 2)).toEqual([
      ["Player", "Tasks", "Schedules", "Objects"],
      [`Alice (#${ALICE})`, "4 of 3", "1 of 10", "0 of 5"], // Sorted first by task count; over quota.
    ]);
    expect(rows()[2].slice(0, 3)).toEqual([`Merlin (#${MERLIN})`, "3", "1"]); // Wizards have no quota limits.
    expect(within(table).getByText("4 of 3").dataset.full).toBe("true");
    expect(within(table).getByText("1 of 10").dataset.full).toBeUndefined();
    expect(within(table).getByRole("img", { name: "online" })).toBeDefined();
    expect(within(usage).getByText("Tasks are those waiting to run. A command running now is not counted.")).toBeDefined();
    // Going offline updates the usage table on the next poll.
    server.statuses.set(ALICE, "offline");
    await waitFor(() => expect(screen.getByRole("region", { name: "Usage (1)" })).toBeDefined());
  });

  it("has no usage from a server that lists none, and says nothing of it", async () => {
    const server = mockServer({ loggedIn: "merlin" });
    withoutRoutes(server, /^\/api\/admin\/usage$/);
    render(<TasksPane active oversight="wizard" onOpenVerb={vi.fn()} />);
    await task(21);
    await waitFor(() => expect(sent(server, "GET", "/api/admin/usage").length).toBeGreaterThan(0));
    await pause(20);
    expect(screen.queryByRole("region", { name: /^Usage/ })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
