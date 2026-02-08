module.exports = {
  apps: [{
    name: 'campbot',
    script: 'bot.py',
    interpreter: './venv/bin/python',
    interpreter_args: '-B',
    cwd: '/data/data/com.termux/files/home/campbot',
    
    // Важно для предотвращения конфликта polling
    instances: 1,
    exec_mode: 'fork',
    
    // Graceful shutdown
    kill_timeout: 5000,
    wait_ready: false,
    
    // Автоперезапуск
    autorestart: true,
    max_restarts: 10,
    restart_delay: 3000,
    
    // Логи
    error_file: '/data/data/com.termux/files/home/.pm2/logs/campbot-error.log',
    out_file: '/data/data/com.termux/files/home/.pm2/logs/campbot-out.log',
    merge_logs: true,
    log_date_format: 'YYYY-MM-DD HH:mm:ss',
    
    // Переменные окружения
    env: {
      PYTHONUNBUFFERED: '1',
    },
  }]
};