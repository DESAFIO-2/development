const { colors, fontSize, fontFamily, borderRadius } = require('./src/theme/tokens');

/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ['./src/**/*.{js,jsx,ts,tsx}'],
  presets: [require('nativewind/preset')],
  theme: {
    extend: {
      colors,
      fontSize,
      fontFamily,
      borderRadius,
    },
  },
  plugins: [],
};
