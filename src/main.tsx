import React from 'react';
import ReactDOM from 'react-dom/client';
// React 19 兼容补丁：antd v5 的静态方法（message / Modal.info / notification）
// 依赖已被 React 19 移除的 ReactDOM.render，不引入补丁会「调用成功但界面毫无反馈」。
// 必须在任何 antd 组件渲染之前引入。
import '@ant-design/v5-patch-for-react-19';
import App from './App';
import './index.css';
import { applyThemeTokens } from './theme/palette';
import { useUIStore } from './store/ui-store';
import { installTauriBridge } from './tauri/bridge';

// 画出第一帧之前就把主题令牌写进 :root：不然会先按样式表里的兜底色闪一下再变成用户选的主题
applyThemeTokens(useUIStore.getState().theme);

// 在 Tauri 壳里安装 electronAPI / rpaNext 兼容层（Electron 与浏览器预览里是空操作，必须在渲染前完成）
installTauriBridge();

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
