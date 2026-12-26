import { fireEvent, waitFor, within } from '@testing-library/react';

/** Clicks the button once it is enabled. A button that needs a read (Edit of a settings
 * page) is on screen, disabled, before the answer: `findByRole` returns it at once, and a
 * click on a disabled button does nothing, so the test then waits 5 s for a dialog that
 * nothing opens (#867). A button that never becomes enabled fails here, by name. */
export async function clickEnabled(
  name: string,
  scope: HTMLElement = document.body,
  timeout?: number,
) {
  const button = await waitFor(
    () => {
      const found = within(scope).getByRole<HTMLButtonElement>('button', { name });
      if (found.disabled) throw new Error(`the button "${name}" is still disabled`);
      return found;
    },
    timeout === undefined ? {} : { timeout },
  );
  fireEvent.click(button);
}
