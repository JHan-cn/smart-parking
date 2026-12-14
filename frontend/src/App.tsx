import { Navigate, Route, Routes, useLocation } from 'react-router-dom';
import type { ReactNode } from 'react';
import { useAuth } from './hooks/useAuth';
import { LiveProvider } from './hooks/LiveContext';
import { Layout } from './components/Layout';
import { Login } from './pages/Login';
import { Dashboard } from './pages/Dashboard';
import { Entry } from './pages/Entry';
import { Exit } from './pages/Exit';
import { Sessions } from './pages/Sessions';
import { Orders } from './pages/Orders';
import { Vision } from './pages/Vision';
import { MobilePay } from './pages/MobilePay';

function Protected({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  const location = useLocation();
  if (loading) {
    return <div className="empty" style={{ paddingTop: 120 }}>正在校验登录状态…</div>;
  }
  if (!user) return <Navigate to="/login" state={{ from: location.pathname }} replace />;
  return <LiveProvider>{children}</LiveProvider>;
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/pay/:orderNo" element={<MobilePay />} />
      <Route
        element={
          <Protected>
            <Layout />
          </Protected>
        }
      >
        <Route path="/" element={<Dashboard />} />
        <Route path="/entry" element={<Entry />} />
        <Route path="/exit" element={<Exit />} />
        <Route path="/sessions" element={<Sessions />} />
        <Route path="/orders" element={<Orders />} />
        <Route path="/vision" element={<Vision />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
