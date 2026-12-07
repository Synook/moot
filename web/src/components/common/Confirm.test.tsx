import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { useConfirm, type ConfirmRequest } from "./Confirm";

const DROP: ConfirmRequest = { title: "Drop the lamp?", text: "It falls here.", action: "Drop" };
const BREAK: ConfirmRequest = { title: "Break the lamp?", text: "You can't undo this.", action: "Break" };

/** Test harness rendering ask triggers and the confirmation dialog. */
function Asker({ answers, request = DROP }: { answers: boolean[]; request?: ConfirmRequest }) {
  const [ask, dialog] = useConfirm();
  return (
    <>
      <button type="button" onClick={() => void ask(request).then((yes) => answers.push(yes))}>
        Ask
      </button>
      <button type="button" onClick={() => void ask(BREAK).then((yes) => answers.push(yes))}>
        Ask again
      </button>
      {dialog}
    </>
  );
}

describe("useConfirm", () => {
  it("asks in the app's dialog, and answers what the player chose", async () => {
    const answers: boolean[] = [];
    const native = vi.spyOn(window, "confirm");
    render(<Asker answers={answers} />);
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    const dialog = screen.getByRole("alertdialog", { name: "Drop the lamp?", description: "It falls here." });
    await userEvent.click(within(dialog).getByRole("button", { name: "Drop" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    await userEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Cancel" }));
    expect(answers).toEqual([true, false]);
    expect(native).not.toHaveBeenCalled();
  });

  it("answers no to a question asked again before it is answered, and as it goes", async () => {
    const answers: boolean[] = [];
    const { unmount } = render(<Asker answers={answers} />);
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    act(() => screen.getByRole("button", { name: "Ask again", hidden: true }).click());
    await act(async () => {}); // flush resolved answers
    expect(answers).toEqual([false]);
    expect(screen.getByRole("alertdialog").getAttribute("aria-labelledby")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Break the lamp?" })).toBeDefined();
    unmount();
    await act(async () => {});
    expect(answers).toEqual([false, false]);
  });
});
