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
    {
      pattern: /^(bg|text|border|ring|accent|from|to)-(gray|neutral|red|orange|amber|yellow|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|pink|rose)-(200|300|400|500|600|700|800|900|950)$/,
      variants: ['hover', 'focus', 'peer-checked'],
    },
    {
      pattern: /^(bg|border|ring|from|to)-(gray|neutral|red|orange|amber|yellow|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|pink|rose)-(400|500|600|700|800|900|950)\/(20|30|40|50|60)$/,
      variants: ['hover', 'focus'],
    },
  ],
  theme: {
    extend: {},
  },
  plugins: [],
};
