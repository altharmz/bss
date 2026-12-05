import { readFileSync } from 'node:fs';
import { expect, type Cookie, type Page, type Response } from '@playwright/test';

export function identity(role: 'admin' | 'user') {
  const credentials = JSON.parse(readFileSync('/web/.e2e/credentials.json', 'utf8')) as Record<
    'admin' | 'user',
    { username: string; password: string }
  >;
  return credentials[role];
}

// #655: the app takes 20 sign-in attempts a minute per address (limit_login in
// app/internal/users.py), and every test signs in from the one e2e container, so a full run
// went over it and a late test stayed on the sign-in page with a 429. Each worker process
// signs the admin in through the form once; its later tests put that session cookie into
// their own context. The user role always uses the form: its test changes the password and
// signs out, which ends the session.
let adminSession: Cookie[] | undefined;

function sessionAnswer(page: Page, method: 'GET' | 'POST'): Promise<Response> {
  return page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/internal/v1/session' &&
      response.request().method() === method,
  );
}

export async function signIn(page: Page, role: 'admin' | 'user' = 'admin') {
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
  if (role === 'admin' && adminSession) {
    await page.context().addCookies(adminSession);
    const answer = sessionAnswer(page, 'GET');
    await page.reload();
    if ((await answer).status() === 200) return;
    adminSession = undefined; // the session ended: sign in through the form again
    await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
  }
  const user = identity(role);
  await page.getByLabel('Username').fill(user.username);
  await page.getByLabel('Password', { exact: true }).fill(user.password);
  const answer = sessionAnswer(page, 'POST');
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  const response = await answer;
  // a refused sign-in fails here with its answer, not later as a missing heading
  expect(response.status(), `sign-in answered ${await response.text()}`).toBe(200);
  if (role === 'admin') adminSession = await page.context().cookies();
}
