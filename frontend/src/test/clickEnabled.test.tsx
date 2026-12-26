import { render, screen } from '@testing-library/react';
import { useEffect, useState } from 'react';
import { expect, it, vi } from 'vitest';
import { clickEnabled } from './clickEnabled';

// #867: the click waits for the button, as an operator would

function LateButton({ onClick, after }: { onClick: () => void; after: number | null }) {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    if (after === null) return;
    const timer = setTimeout(() => setReady(true), after);
    return () => clearTimeout(timer);
  }, [after]);
  return (
    <button type="button" disabled={!ready} onClick={onClick}>
      Edit
    </button>
  );
}

it('clicks a button that is disabled at first once it is enabled', async () => {
  const onClick = vi.fn();
  render(<LateButton onClick={onClick} after={20} />);
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Edit' }).disabled).toBe(true);
  await clickEnabled('Edit');
  expect(onClick).toHaveBeenCalledOnce();
});

it('names the button that never becomes enabled', async () => {
  const onClick = vi.fn();
  render(<LateButton onClick={onClick} after={null} />);
  await expect(clickEnabled('Edit', document.body, 100)).rejects.toThrow(
    'the button "Edit" is still disabled',
  );
  expect(onClick).not.toHaveBeenCalled();
});
