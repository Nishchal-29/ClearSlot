const clientId = import.meta.env.VITE_COGNITO_CLIENT_ID;
const domain = import.meta.env.VITE_COGNITO_DOMAIN;
const userPool = import.meta.env.VITE_COGNITO_USER_POOL_ID;
const identityPool = import.meta.env.VITE_COGNITO_IDENTITY_POOL_ID;
const publicUrl = import.meta.env.VITE_PUBLIC_API_URL;
const region = 'ap-southeast-2';
const pendingKey = 'clearslot-planner-oauth';
const tokenKey = 'clearslot-planner-id-token';
const utf8 = new TextEncoder();
export const hostedPlanner = Boolean(clientId && domain && userPool && identityPool && publicUrl);

const callback = () => window.location.origin + '/';
const base64url = (data: Uint8Array) => btoa(String.fromCharCode(...data))
  .replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');

export async function startPlannerSignIn() {
  const state = base64url(crypto.getRandomValues(new Uint8Array(24)));
  const verifier = base64url(crypto.getRandomValues(new Uint8Array(48)));
  const challenge = base64url(new Uint8Array(await crypto.subtle.digest('SHA-256', utf8.encode(verifier))));
  sessionStorage.setItem(pendingKey, JSON.stringify({ state, verifier }));
  const query = new URLSearchParams({ client_id: clientId, redirect_uri: callback(), response_type: 'code',
    scope: 'openid', state, code_challenge: challenge, code_challenge_method: 'S256' });
  window.location.assign(`${domain}/oauth2/authorize?${query}`);
}

export function hasPlannerCallback() {
  const params = new URLSearchParams(window.location.search);
  return hostedPlanner && Boolean(sessionStorage.getItem(pendingKey)) &&
    (params.has('code') || params.has('error'));
}

let exchange: Promise<void> | undefined;
export function completePlannerSignIn() {
  exchange ??= (async () => {
    const params = new URLSearchParams(window.location.search);
    const pending = sessionStorage.getItem(pendingKey);
    sessionStorage.removeItem(pendingKey);
    window.history.replaceState(null, '', callback());
    if (!pending || params.has('error')) throw new Error('Planner sign-in was cancelled.');
    const { state, verifier } = JSON.parse(pending);
    const code = params.get('code');
    if (!code || !state || state !== params.get('state')) throw new Error('Planner sign-in expired. Try again.');
    const body = new URLSearchParams({ grant_type: 'authorization_code', client_id: clientId, code,
      code_verifier: verifier, redirect_uri: callback() });
    const reply = await fetch(`${domain}/oauth2/token`, { method: 'POST', body, signal: AbortSignal.timeout(12_000) });
    if (!reply.ok) throw new Error('Planner sign-in failed. Try again.');
    const { id_token, expires_in } = await reply.json();
    if (typeof id_token !== 'string' || typeof expires_in !== 'number') throw new Error('Invalid sign-in response.');
    sessionStorage.setItem(tokenKey, JSON.stringify({ token: id_token, until: Date.now() + expires_in * 1000 }));
  })();
  return exchange;
}

function token() {
  const value = JSON.parse(sessionStorage.getItem(tokenKey) ?? 'null') as { token: string; until: number } | null;
  return value && value.until > Date.now() + 30_000 ? value.token : undefined;
}

export function plannerSignedIn() {
  return Boolean(token());
}

async function identityCall(operation: string, body: object, signal: AbortSignal) {
  const reply = await fetch(`https://cognito-identity.${region}.amazonaws.com/`, {
    method: 'POST', headers: { 'Content-Type': 'application/x-amz-json-1.1', 'X-Amz-Target': `AWSCognitoIdentityService.${operation}` },
    body: JSON.stringify(body), signal,
  });
  if (!reply.ok) throw new Error('Planner access could not be verified. Sign in again.');
  return reply.json();
}

let credentials: { accessKeyId: string; secretAccessKey: string; sessionToken: string; until: number } | undefined;

export async function signedPlanningRequest(path: 'intent/parse' | 'voice/transcribe', body: string | Blob,
                                            contentType: string, signal: AbortSignal) {
  const idToken = token();
  if (!idToken) throw new Error('Your planner sign-in expired. Sign in again.');
  if (!credentials || credentials.until <= Date.now() + 60_000) {
    const Logins = { [`cognito-idp.${region}.amazonaws.com/${userPool}`]: idToken };
    const identity = await identityCall('GetId', { IdentityPoolId: identityPool, Logins }, signal);
    const result = await identityCall('GetCredentialsForIdentity', { IdentityId: identity.IdentityId, Logins }, signal);
    const value = result.Credentials;
    credentials = { accessKeyId: value.AccessKeyId, secretAccessKey: value.SecretKey,
      sessionToken: value.SessionToken, until: value.Expiration * 1000 };
  }
  const [{ SignatureV4 }, { Sha256 }] = await Promise.all([import('@smithy/signature-v4'), import('@aws-crypto/sha256-browser')]);
  const base = new URL(publicUrl);
  const pathname = `${base.pathname.replace(/\/public\/?$/, '')}/api/v1/${path}`;
  const payload = typeof body === 'string' ? body : await body.arrayBuffer();
  const signer = new SignatureV4({ credentials, region, service: 'execute-api', sha256: Sha256 });
  const signed = await signer.sign({ method: 'POST', protocol: 'https:', hostname: base.hostname,
    path: pathname, headers: { host: base.host, 'content-type': contentType }, body: payload });
  delete signed.headers.host;
  return fetch(base.origin + pathname, { method: 'POST', body: payload, headers: signed.headers, signal });
}
