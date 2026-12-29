// The screens a hosted SetupLabs adds: signing in, choosing a password, the account and privacy.
import { ask, count, draw, html } from './common.js';

const post = (path, value) => ask(path, { method: 'POST', body: JSON.stringify(value ?? {}) });
export const size = (bytes) => (bytes < 1e9 ? `${Math.round(bytes / 1e6)} MB` : `${(bytes / 1e9).toFixed(1)} GB`);

/** Runs `act` when the form is sent, and shows what went wrong if it fails. */
function onSend(form, act) {
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const button = form.querySelector('button');
    const said = form.querySelector('[role=status]');
    button.disabled = true;
    said.textContent = '';
    try {
      said.textContent = (await act(form.elements)) ?? '';
    } catch (error) {
      said.textContent = error.message;
    }
    button.disabled = false;
  });
}

export function showSignIn(page, done) {
  draw(page, html`<section class="first"><h1>See where your lap time goes.</h1>
    <p class="lede">SetupLabs reads your iRacing telemetry, shows where you lose time, and tells you whether a setup change is worth a test drive.</p>
    <div class="halves" style="margin-top:44px">
    <form id="signin" class="fields"><h2>Sign in</h2>
      <label>Email<input name="email" type="email" autocomplete="username" required></label>
      <label>Password<input name="password" type="password" autocomplete="current-password" required></label>
      <button class="go">Sign in</button><p role="status"></p></form>
    <form id="link" class="fields"><h2>Create an account</h2>
      <p class="soft">Or choose a new password, if you forgot yours. Either way, we email you a link.</p>
      <label>Email<input name="email" type="email" autocomplete="email" required></label>
      <button class="open">Email me a link</button><p role="status"></p></form></div>
    <p class="soft" style="margin-top:44px"><a href="#/privacy">What SetupLabs keeps about you</a></p></section>`);
  onSend(page.querySelector('#signin'), async ({ email, password }) => {
    await post('/api/signin', { email: email.value, password: password.value });
    done();
  });
  onSend(page.querySelector('#link'), ({ email }) => sendLink(email.value));
}

async function sendLink(email) {
  await post('/api/link', { email });
  return `Check ${email} for a link. It works for an hour. If it isn't there in a few minutes, look in your spam folder.`;
}

export function showPassword(page, token, done) {
  draw(page, html`<section class="first"><h1>Choose your password</h1>
    <form class="fields" style="margin-top:28px">
      <label>New password<input name="password" type="password" autocomplete="new-password" minlength="10" maxlength="200" required aria-describedby="rule"></label>
      <p class="soft" id="rule">At least 10 characters. You will be signed out everywhere else.</p>
      <button class="go">Save and sign in</button><p role="status"></p></form>
    <p class="soft" style="margin-top:28px"><a href="#/files">Go to sign in</a></p></section>`);
  onSend(page.querySelector('form'), async ({ password }) => {
    await post('/api/password', { token, password: password.value });
    done();
  });
}

export function showAccount(page, session, signedOut) {
  draw(page, html`<section class="first"><h1>Your account</h1><p class="lede">${session.email}</p>
    <div class="space"><p>${size(session.used)} of ${size(session.space)} used</p>
      <span class="bar"><span style="width:${Math.min(100, (session.used / session.space) * 100)}%"></span></span></div>
    <div class="actions" style="margin-top:28px"><button class="open" id="out">Sign out</button><button class="open" id="change">Change password</button></div>
    <p role="status" id="said" style="margin-top:16px"></p>
    <p class="soft" style="margin-top:16px"><a href="#/privacy">What SetupLabs keeps about you</a></p></section>
    ${session.admin && html`<section class="panel" id="users"><h2>Users</h2></section>`}
    <section><h2>Delete your account</h2><p class="lede">This deletes your account, your files and your results. It can't be undone.</p>
    <form class="fields" style="margin-top:20px"><input type="hidden" name="email" autocomplete="username" value="${session.email}">
      <label>Password<input name="password" type="password" autocomplete="current-password" required></label>
      <button class="open">Delete everything</button><p role="status"></p></form></section>`);
  const said = page.querySelector('#said');
  const run = (act) => async () => {
    try { said.textContent = (await act()) ?? ''; } catch (error) { said.textContent = error.message; }
  };
  page.querySelector('#out').addEventListener('click', run(async () => { await post('/api/signout'); signedOut(); }));
  page.querySelector('#change').addEventListener('click', run(() => sendLink(session.email)));
  onSend(page.querySelector('form'), async ({ password }) => {
    await post('/api/account/remove', { password: password.value });
    signedOut();
  });
  if (session.admin) showUsers(page.querySelector('#users'), session);
}

async function showUsers(box, session) {
  const day = (t) => new Date(t * 1000).toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric' });
  let found;
  try {
    found = await ask('/api/users');
  } catch (error) {
    draw(box, html`<h2>Users</h2><p class="lede">${error.message}</p>`);
    return;
  }
  const { users, most } = found;
  draw(box, html`<h2>Users</h2><p class="lede">${count(users.length, 'user')}, with room for ${most}. Together they use ${size(users.reduce((sum, u) => sum + u.used, 0))}. Only you can see this list.</p>
    <div class="scroll" tabindex="0" role="region" aria-label="Users" style="margin-top:16px"><table class="rows" style="min-width:620px"><thead><tr><th scope="col">Email</th><th scope="col">Joined</th><th scope="col">Last here</th><th scope="col">Space</th><th scope="col"><span class="unseen">Remove</span></th></tr></thead>
    <tbody>${users.map((u) => html`<tr><th scope="row">${u.email}</th><td>${day(u.joined)}</td><td>${day(u.seen)}</td><td>${size(u.used)}</td><td>${u.email !== session.email && html`<button class="link" data-id="${u.id}">Remove</button>`}</td></tr>`)}</tbody></table></div><p role="status"></p>`);
  box.querySelectorAll('[data-id]').forEach((button) => askTwice(button, 'Delete this user and their files?', async () => {
    try {
      await post('/api/users/remove', { id: Number(button.dataset.id) });
      showUsers(box, session);
    } catch (error) {
      box.querySelector('[role=status]').textContent = error.message;
    }
  }));
}

/** A button that needs a second press, for things that can't be undone. */
export function askTwice(button, question, act) {
  const text = button.textContent;
  button.addEventListener('click', () => {
    if (button.textContent === text) {
      button.removeAttribute('aria-label');
      button.textContent = question;
    } else { button.disabled = true; act(); }
  });
  button.addEventListener('blur', () => { button.textContent = text; });
}

export function showPrivacy(page) {
  draw(page, html`<section class="first"><h1>What SetupLabs keeps about you</h1><div class="lede plain">
    <h3>What is stored</h3><p>Your email address, a scrambled form of your password that can't be turned back into it, when you joined and were last here, the files you add, and the results made from them. iRacing writes the names of the other drivers in a session into its telemetry files, so those are stored too.</p>
    <h3>Who can see it</h3><p>Other users can't see your files or results. The person who runs this site can see your email address and could open the files on the server. The companies that host the site and send its emails handle this data for it. Nothing is sold or used for ads.</p>
    <h3>Cookies</h3><p>One, which keeps you signed in for up to 30 days after your last visit. There is no tracking.</p>
    <h3>Deleting it</h3><p>You can remove single files on the Files screen, and everything on the Account screen. It is deleted right away. Backup copies of the server's disk can hold it for a few more days.</p>
    <h3>No promises</h3><p>SetupLabs is a hobby project, not made or approved by iRacing. Its advice can be wrong, and the site can go down. Keep your own copies of your files.</p>
    </div><p style="margin-top:28px"><a href="#/files">Back</a></p></section>`);
}
