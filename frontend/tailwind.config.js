// Tema da PRODUÇÃO do DVRweb (o mesmo visual do v1): paleta padrão do Tailwind, fonte do
// sistema e o azul da marca. (O redesign "sala de rack" do ambiente de teste não foi aprovado.)
module.exports = {
  content: ["./index.html", "./js/**/*.js"],
  theme: {
    extend: {
      colors: {
        marca: { DEFAULT: "#2b4c9b", escuro: "#213c7c", claro: "#e8eef9" },
      },
    },
  },
  plugins: [],
};
