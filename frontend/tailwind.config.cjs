/** @type {import('tailwindcss').Config} */
module.exports = {
    content: ["./index.html", "./src/**/*.{ts,tsx}"],
    theme: {
        extend: {
            fontFamily: {
                sans: ['Inter', 'sans-serif'],
                display: ['Outfit', 'sans-serif'],
            },
            colors: {
                deep: '#121a15',
                surface: '#19231c',
                'surface-hover': '#26382b',
                border: '#35463a',
            },
            boxShadow: {
                'subtle': '0 4px 24px -4px rgba(0, 0, 0, 0.2)',
            }
        }
    },
    plugins: []
};
