/** @type {import('tailwindcss').Config} */
export default {
    content: [
        "./index.html",
        "./src/**/*.{js,ts,jsx,tsx}",
    ],
    safelist: [
        'text-cyan-400', 'bg-cyan-400',
        'text-amber-500', 'bg-amber-500',
        'text-emerald-400', 'bg-emerald-400',
        'text-violet-400', 'bg-violet-400',
        'text-rose-400', 'bg-rose-400',
        'text-sky-400', 'bg-sky-400',
        'text-blue-400', 'bg-blue-400',
        'text-pink-400', 'bg-pink-400',
        'text-teal-400', 'bg-teal-400',
    ],
    theme: {
        extend: {
            colors: {
                nov: {
                    blue: '#004B8D',  // Classic NOV Blue
                    dark: 'var(--bg-theme, #0B1120)',  // Deep background
                    card: 'var(--card-bg, #151E32)',  // Card background
                    border: 'var(--card-border, rgba(255, 255, 255, 0.08))',
                    accent: '#00A3E0', // Cyan accent
                    warning: '#F59E0B',
                    danger: '#EF4444',
                    success: '#10B981',
                }
            },
            fontFamily: {
                mono: ['JetBrains Mono', 'monospace'],
                sans: ['Inter', 'sans-serif'],
            }
        },
    },
    plugins: [],
}
