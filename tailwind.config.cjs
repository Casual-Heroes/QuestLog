/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    './app/templates/**/*.html',
    './app/questlog_web/templates/**/*.html',
    './app/static/**/*.js',
    './app/questlog_web/static/**/*.js',
    './app/**/*.py',
  ],
  safelist: [
    // Only these colour utilities are assembled dynamically. Literal classes
    // elsewhere are discovered through the content paths above. Keeping this
    // list narrow prevents Tailwind from emitting every colour, state, and
    // opacity permutation into the critical stylesheet.
    {
      pattern: /^text-(gray|neutral|red|orange|amber|yellow|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|pink|rose)-(300|400|500|600)$/,
    },
    {
      pattern: /^bg-(gray|neutral|red|orange|amber|yellow|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|pink|rose)-(500|600|700)(\/(10|20|30))?$/,
      variants: ['hover'],
    },
    {
      pattern: /^border-(gray|neutral|red|orange|amber|yellow|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|pink|rose)-(500|600)(\/(30|35|40|50))?$/,
      variants: ['hover', 'focus'],
    },
    {
      pattern: /^(accent|ring)-(gray|neutral|red|orange|amber|yellow|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|pink|rose)-(400|500)$/,
    },
    {
      pattern: /^ring-(gray|neutral|red|orange|amber|yellow|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|pink|rose)-500\/50$/,
    },
    {
      pattern: /^bg-(gray|neutral|red|orange|amber|yellow|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|pink|rose)-900\/60$/,
    },
    {
      pattern: /^from-(gray|neutral|red|orange|amber|yellow|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|pink|rose)-900\/30$/,
    },
  ],
  theme: {
    extend: {},
  },
  plugins: [],
};
