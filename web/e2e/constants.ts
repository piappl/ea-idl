/** The port and token the end-to-end server runs with (globalSetup, config and specs share them). */
export const PORT = 8799;
export const TOKEN = "e2e-token";
export const BASE_URL = `http://127.0.0.1:${PORT}`;
/** The header every write to the API carries. */
export const WRITE = { "X-Eaedit": "1" };
