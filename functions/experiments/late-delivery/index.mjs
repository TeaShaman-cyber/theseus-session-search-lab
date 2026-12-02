import { neon } from '@neondatabase/serverless';
import { makeProbe } from './probe.mjs';

const sql = neon(process.env.DATABASE_URL);
export default makeProbe({
  revision: process.env.PROBE_REVISION,
  digest: process.env.PROBE_TOKEN_SHA256,
  sleep: async seconds => { await sql.query('SELECT pg_sleep($1::double precision)', [seconds]); },
});
