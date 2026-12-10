import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import Owner from './Owner';
import PublicView from './PublicView';
import './styles.css';

// /p/<code> is the customers' page (share link); everything else is the owner's dashboard.
const share = window.location.pathname.match(/^\/p\/([A-Za-z0-9_-]{20,})\/?$/);

createRoot(document.getElementById('root')!).render(
  <StrictMode>{share ? <PublicView token={share[1]} /> : <Owner />}</StrictMode>,
);
