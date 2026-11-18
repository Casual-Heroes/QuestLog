/* Fixed private calculator entrypoint. Only JSON data is accepted, never code. */
'use strict';
const calculate = require('./static/questlog_web/r2_matchup.js');
let bytes = 0;
const chunks = [];
process.stdin.on('data', chunk => {
  bytes += chunk.length;
  if (bytes > 16 * 1024 * 1024) process.exit(2);
  chunks.push(chunk);
});
process.stdin.on('end', () => {
  try {
    const input = JSON.parse(Buffer.concat(chunks).toString('utf8'));
    const result = calculate(input);
    const output = JSON.stringify(result);
    if (output.length > 512 * 1024) process.exit(2);
    process.stdout.write(output);
  } catch (_) { process.exit(2); }
});
