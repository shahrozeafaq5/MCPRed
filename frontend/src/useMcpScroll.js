import { useEffect, useRef } from 'react';
import Lenis from 'lenis';
import 'lenis/dist/lenis.css';

// The application's hash router owns navigation. Lenis only handles scrolling.
export function useMcpScroll(route) {
  const instance = useRef(null);
  const previousRoute = useRef(null);
  useEffect(() => {
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
    const coarse = window.matchMedia('(pointer: coarse)');
    const dispose = () => { instance.current?.destroy(); instance.current = null; };
    const configure = () => {
      dispose();
      if (motion.matches || coarse.matches) return;
      instance.current = new Lenis({
        autoRaf: true,
        lerp: 0.16,
        smoothWheel: true,
        syncTouch: false,
        anchors: false,
        prevent: node => node instanceof Element && !!node.closest('dialog, pre, textarea, select, input, [contenteditable], .table-scroll, .sidebar, [data-lenis-prevent]'),
      });
    };
    configure();
    motion.addEventListener('change', configure);
    coarse.addEventListener('change', configure);
    return () => {
      motion.removeEventListener('change', configure);
      coarse.removeEventListener('change', configure);
      dispose();
    };
  }, []);
  useEffect(() => {
    const previous = previousRoute.current;
    previousRoute.current = route;
    const workspace = route === '/app' || route.startsWith('/app/');
    const wasWorkspace = previous && (previous === '/app' || previous.startsWith('/app/'));
    // Do not reset a workspace scroll position on pagination/detail rerenders.
    if (workspace && wasWorkspace) return;
    const frame = requestAnimationFrame(() => {
      const section = route === '/overview' ? 'overview' : route === '/workflow' ? 'workflow' : null;
      const target = section ? document.getElementById(section) : 0;
      if (target === null) return;
      const lenis = instance.current;
      if (lenis) lenis.scrollTo(target, { immediate: !section, force: true, offset: section ? -22 : 0 });
      else if (section) target.scrollIntoView({ behavior: 'auto', block: 'start' });
      else window.scrollTo(0, 0);
    });
    return () => cancelAnimationFrame(frame);
  }, [route]);
}
