/** @type {import('tailwindcss').Config} */
// Tokens and the reason for each live in DESIGN.md. Semantic names only: no raw palette classes in components.
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        canvas: '#0a0c11',
        surface: '#10131a',
        raised: '#171b24',
        line: { DEFAULT: '#232936', strong: '#343c4d' },
        ink: { DEFAULT: '#e9ebf1', muted: '#afb5c3', subtle: '#8a92a5' },
        allow: '#5fc993',
        review: '#e5ad48',
        block: '#f2715f',
        zombie: '#a996ff',
        accent: { DEFAULT: '#a996ff', soft: 'rgba(169,150,255,0.12)' },
      },
      fontFamily: {
        sans: ['"IBM Plex Sans"', 'ui-sans-serif', 'system-ui', 'sans-serif'],
        mono: ['"IBM Plex Mono"', 'ui-monospace', 'SFMono-Regular', 'Consolas', 'monospace'],
      },
      borderRadius: { sm: '3px', DEFAULT: '5px', md: '6px' },
      keyframes: {
        'row-in': {
          '0%': { backgroundColor: 'rgba(236,235,231,0.10)' },
          '100%': { backgroundColor: 'rgba(236,235,231,0)' },
        },
        'fade-up': {
          '0%': { opacity: '0', transform: 'translateY(4px)' },
          '100%': { opacity: '1', transform: 'translateY(0)' },
        },
      },
      animation: { 'row-in': 'row-in 900ms ease-out', 'fade-up': 'fade-up 220ms ease-out' },
    },
  },
  plugins: [],
}
