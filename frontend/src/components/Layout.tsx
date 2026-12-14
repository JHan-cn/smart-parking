import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import { useLiveContext } from '../hooks/LiveContext';
import {
  IconBarrier,
  IconDashboard,
  IconEntry,
  IconExit,
  IconList,
  IconLogout,
  IconScan,
  IconReceipt,
} from './Icons';
import { fmtTime } from '../utils/format';

const NAV = [
  { to: '/', label: '运营总览', icon: IconDashboard, title: '运营总览', sub: '车场实时态势与经营数据' },
  { to: '/entry', label: '入口终端', icon: IconEntry, title: '入口终端', sub: '车牌识别 · 自动建档 · 入口抬杆' },
  { to: '/exit', label: '出口终端', icon: IconExit, title: '出口终端', sub: '计费 · 扫码支付 · 出口抬杆' },
  { to: '/sessions', label: '停车记录', icon: IconList, title: '停车记录', sub: '在场车辆与历史停放明细' },
  { to: '/orders', label: '收费流水', icon: IconReceipt, title: '收费流水', sub: '订单、渠道与支付状态' },
  { to: '/vision', label: '图像实验台', icon: IconScan, title: '图像处理实验台', sub: '识别流水线逐阶段可视化' },
];

export function Layout() {
  const { user, logout } = useAuth();
  const { connected, lastUpdate } = useLiveContext();
  const location = useLocation();
  const navigate = useNavigate();
  const meta = NAV.find((item) => item.to === location.pathname) ?? NAV[0];

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">
            <IconBarrier size={20} />
          </div>
          <div>
            <div className="brand-name">智慧停车</div>
            <div className="brand-sub">UNATTENDED PARKING</div>
          </div>
        </div>

        <nav className="nav">
          <div className="nav-group">核心业务</div>
          {NAV.slice(0, 3).map((item) => (
            <NavLink key={item.to} to={item.to} className={({ isActive }) => `nav-item${isActive ? ' active' : ''}`}>
              <item.icon />
              {item.label}
            </NavLink>
          ))}
          <div className="nav-group">数据与工具</div>
          {NAV.slice(3).map((item) => (
            <NavLink key={item.to} to={item.to} className={({ isActive }) => `nav-item${isActive ? ' active' : ''}`}>
              <item.icon />
              {item.label}
            </NavLink>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className="avatar">{(user?.display_name || 'A').slice(0, 1)}</div>
          <div className="user-meta">
            <div className="user-name">{user?.display_name || '管理员'}</div>
            <div className="user-role">{user?.role === 'ADMIN' ? '系统管理员' : '操作员'}</div>
          </div>
          <button
            className="btn btn-ghost btn-icon"
            title="退出登录"
            onClick={async () => {
              await logout();
              navigate('/login');
            }}
          >
            <IconLogout size={17} />
          </button>
        </div>
      </aside>

      <div className="main">
        <header className="topbar">
          <div>
            <h1>{meta.title}</h1>
            <div className="topbar-sub">{meta.sub}</div>
          </div>
          <div className="topbar-right">
            <span className={`live-pill${connected ? '' : ' off'}`}>
              <span className="live-dot" />
              {connected ? '实时链路已连接' : '实时链路重连中'}
            </span>
            <span className="small dim mono">{lastUpdate ? fmtTime(lastUpdate) : '--:--:--'}</span>
          </div>
        </header>
        <main className="content">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
