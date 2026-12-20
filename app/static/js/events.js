/* Lovingcool_Controler · SSE 订阅:设备 / 推流状态变化由服务端推送,浏览器只负责更新界面 */

export const STATE_TEXT = {
  disconnected: "未连接",
  connecting: "连接中",
  connected: "已连接",
  restarting: "重启中",
  recovering: "恢复中",
  error: "出错",
};

export const STATE_SEVERITY = {
  disconnected: "neutral",
  connecting: "attention",
  connected: "success",
  restarting: "attention",
  recovering: "attention",
  error: "critical",
};

/**
 * 订阅服务端事件。handlers: { devices, device, stream, log }
 * 返回 EventSource(浏览器会在断线后自动重连)。
 */
export function subscribe(handlers) {
  const es = new EventSource("/api/events");
  for (const name of ["devices", "device", "stream", "log", "plugins"]) {
    es.addEventListener(name, (ev) => {
      const fn = handlers[name];
      if (!fn) return;
      try {
        fn(JSON.parse(ev.data));
      } catch (e) {
        console.error(`处理 ${name} 事件失败`, e);
      }
    });
  }
  es.onerror = () => {
    /* 浏览器自动重连;这里不弹提示,避免刷屏 */
  };
  return es;
}
