// Configuração pública do app. A chave publicável pode ficar no navegador:
// quem protege os dados é o RLS do banco.
window.SHIFTFLOW_CONFIG = {
  supabaseUrl: "https://mwdnndqmpuxieygbdxmd.supabase.co",
  supabaseKey: "sb_publishable_VNsrEJ3ilsA0qR6lYL7CWQ_G5dior3q",
  // Endereço do motor no Render (ex.: "https://shiftflow-motor.onrender.com").
  // Vazio = pedidos de escala ficam na fila até o motor ser conectado.
  workerUrl: "https://shiftflow-motor.onrender.com",
};
