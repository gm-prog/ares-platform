import React, { useEffect, useRef, useState, useCallback, forwardRef, useImperativeHandle } from 'react';
import * as THREE from 'three';
import { RadialBarChart, RadialBar, PolarAngleAxis } from 'recharts';
import {
  Activity, Cpu, Database, Zap, Terminal as TerminalIcon,
  CheckCircle2, RotateCcw, Volume2, VolumeX, Network, ShieldAlert, Radio,
} from 'lucide-react';
import * as Tone from 'tone';

/* =====================================================================
   ARES — Autonomous Resilience & Engineering System
   Dashboard shell: 3D topology (raw Three.js), glass telemetry card,
   RAG match card, and remediation control HUD.
   ===================================================================== */

const COLORS = {
  bg: '#0B0F17',
  cyan: '#00F2FE',
  emerald: '#00F5A0',
  crimson: '#FF0055',
  amber: '#FFB020',
  textDim: '#8A93A6',
};

const STATUS_COLOR = { healthy: COLORS.cyan, degraded: COLORS.amber, critical: COLORS.crimson };

/* ---------------------- Topology definition ---------------------- */

const NODES = [
  { id: 'fe-1', name: 'web-frontend', tier: 'frontend', size: 0.28, pos: [0, 4.2, 0] },
  { id: 'gw-1', name: 'api-gateway-a', tier: 'gateway', size: 0.3, pos: [-2.4, 2.4, 0.5] },
  { id: 'gw-2', name: 'api-gateway-b', tier: 'gateway', size: 0.3, pos: [2.4, 2.4, -0.5] },
  { id: 'svc-1', name: 'auth-service', tier: 'service', size: 0.28, pos: [-4.2, 0.4, 1.5] },
  { id: 'svc-2', name: 'catalog-service', tier: 'service', size: 0.28, pos: [-1.6, 0.2, 2.6] },
  { id: 'svc-3', name: 'checkout-service', tier: 'service', size: 0.28, pos: [1.4, 0.3, 2.2] },
  { id: 'svc-4', name: 'orders-service', tier: 'service', size: 0.28, pos: [4.0, 0.2, 1.2] },
  { id: 'svc-5', name: 'notify-service', tier: 'service', size: 0.26, pos: [0, -0.6, -3.4] },
  { id: 'cache-1', name: 'redis-cache', tier: 'cache', size: 0.32, pos: [-2.2, -2.1, 0.3] },
  { id: 'cache-2', name: 'session-cache', tier: 'cache', size: 0.3, pos: [2.0, -2.1, -0.6] },
  { id: 'db-1', name: 'orders-db', tier: 'database', size: 0.4, pos: [1.6, -4.1, 0.8] },
  { id: 'db-2', name: 'catalog-db', tier: 'database', size: 0.38, pos: [-1.6, -4.1, -0.4] },
];

const EDGES = [
  ['fe-1', 'gw-1'], ['fe-1', 'gw-2'],
  ['gw-1', 'svc-1'], ['gw-1', 'svc-2'],
  ['gw-2', 'svc-3'], ['gw-2', 'svc-4'], ['gw-2', 'svc-5'],
  ['svc-1', 'cache-2'],
  ['svc-2', 'cache-1'], ['svc-2', 'db-2'],
  ['svc-3', 'db-1'], ['svc-3', 'cache-1'],
  ['svc-4', 'db-1'],
  ['svc-5', 'cache-2'],
];

const BASE_METRICS = {
  'fe-1': { cpu: 18, mem: 22, latency: 12, error: 0.1 },
  'gw-1': { cpu: 24, mem: 28, latency: 9, error: 0.2 },
  'gw-2': { cpu: 26, mem: 30, latency: 10, error: 0.2 },
  'svc-1': { cpu: 22, mem: 31, latency: 14, error: 0.3 },
  'svc-2': { cpu: 28, mem: 34, latency: 15, error: 0.4 },
  'svc-3': { cpu: 30, mem: 33, latency: 13, error: 0.3 },
  'svc-4': { cpu: 27, mem: 32, latency: 12, error: 0.3 },
  'svc-5': { cpu: 19, mem: 25, latency: 11, error: 0.2 },
  'cache-1': { cpu: 15, mem: 41, latency: 3, error: 0.1 },
  'cache-2': { cpu: 14, mem: 38, latency: 3, error: 0.1 },
  'db-1': { cpu: 34, mem: 52, latency: 16, error: 0.2 },
  'db-2': { cpu: 32, mem: 49, latency: 15, error: 0.2 },
};

const RUNBOOKS = {
  db_connection: { title: 'Database Connection Pool Exhaustion', similarity: 0.91,
    steps: ['Check active vs idle connections on the pool', 'Identify long-running queries holding connections', 'Restart the service to release leaked connections', 'Raise max pool size with DB-side headroom'] },
  cpu_saturation: { title: 'CPU Saturation & Thread Pool Starvation', similarity: 0.87,
    steps: ['Spread load via horizontal scale-out', 'Profile hot code paths under load', 'Tune worker pool sizing to available cores'] },
};

const NODE_NAME = Object.fromEntries(NODES.map((n) => [n.id, n.name]));

function computeUpstreamCascade(rootId) {
  const reverseAdj = {};
  EDGES.forEach(([a, b]) => {
    if (!reverseAdj[b]) reverseAdj[b] = [];
    reverseAdj[b].push(a);
  });
  const hopOf = { [rootId]: 0 };
  const order = [{ id: rootId, hop: 0, via: null }];
  let frontier = [rootId];
  let hop = 0;
  while (frontier.length && hop < 6) {
    hop += 1;
    const next = [];
    frontier.forEach((n) => {
      (reverseAdj[n] || []).forEach((caller) => {
        if (!(caller in hopOf)) {
          hopOf[caller] = hop;
          order.push({ id: caller, hop, via: n });
          next.push(caller);
        }
      });
    });
    frontier = next;
  }
  return order;
}

/* =====================================================================
   Component 1 — 3D Node Topology Visualizer (raw Three.js in React)
   ===================================================================== */

const Node3DGraph = forwardRef(function Node3DGraph({ nodeStatus, onSelectNode, selectedNodeId, incidentActive, rootNodeId }, ref) {
  const mountRef = useRef(null);
  const stateRef = useRef({});

  useImperativeHandle(ref, () => ({
    spawnPulse: (fromId, toId, color) => stateRef.current.spawnPulse && stateRef.current.spawnPulse(fromId, toId, color),
  }), []);

  // ---- one-time scene setup ----
  useEffect(() => {
    const mount = mountRef.current;
    const width = mount.clientWidth;
    const height = mount.clientHeight;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(45, width / height, 0.1, 100);
    camera.position.set(0, 0.6, 13);

    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setSize(width, height);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    mount.appendChild(renderer.domElement);

    const group = new THREE.Group();
    scene.add(group);

    // ambient drifting particles
    const particleCount = 220;
    const particlePos = new Float32Array(particleCount * 3);
    for (let i = 0; i < particleCount; i++) {
      particlePos[i * 3] = (Math.random() - 0.5) * 22;
      particlePos[i * 3 + 1] = (Math.random() - 0.5) * 16;
      particlePos[i * 3 + 2] = (Math.random() - 0.5) * 14 - 4;
    }
    const particleGeo = new THREE.BufferGeometry();
    particleGeo.setAttribute('position', new THREE.BufferAttribute(particlePos, 3));
    const particleMat = new THREE.PointsMaterial({
      color: new THREE.Color(COLORS.cyan), size: 0.035, transparent: true,
      opacity: 0.35, blending: THREE.AdditiveBlending, depthWrite: false,
    });
    const particles = new THREE.Points(particleGeo, particleMat);
    scene.add(particles);

    // nodes: core sphere + additive halo
    const nodeMeshes = {};
    NODES.forEach((n) => {
      const nodeGroup = new THREE.Group();
      nodeGroup.position.set(...n.pos);

      const core = new THREE.Mesh(
        new THREE.SphereGeometry(n.size, 24, 24),
        new THREE.MeshBasicMaterial({ color: new THREE.Color(COLORS.cyan) })
      );
      core.userData.nodeId = n.id;
      nodeGroup.add(core);

      const halo = new THREE.Mesh(
        new THREE.SphereGeometry(n.size * 2.1, 16, 16),
        new THREE.MeshBasicMaterial({
          color: new THREE.Color(COLORS.cyan), transparent: true, opacity: 0.18,
          blending: THREE.AdditiveBlending, depthWrite: false,
        })
      );
      nodeGroup.add(halo);

      group.add(nodeGroup);
      nodeMeshes[n.id] = { group: nodeGroup, core, halo, basePos: new THREE.Vector3(...n.pos), phase: Math.random() * Math.PI * 2 };
    });

    // edges
    const edgeMeshes = {};
    EDGES.forEach(([a, b]) => {
      const na = NODES.find((n) => n.id === a);
      const nb = NODES.find((n) => n.id === b);
      const geo = new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(...na.pos), new THREE.Vector3(...nb.pos),
      ]);
      const mat = new THREE.LineBasicMaterial({ color: new THREE.Color(COLORS.cyan), transparent: true, opacity: 0.22 });
      const line = new THREE.Line(geo, mat);
      group.add(line);
      edgeMeshes[`${a}|${b}`] = line;
    });

    // interaction: drag-rotate, wheel-zoom, hover/click raycast
    const raycaster = new THREE.Raycaster();
    const pointerNdc = new THREE.Vector2();
    const dragState = { active: false, lastX: 0, lastY: 0 };
    let hoveredId = null;

    const onPointerDown = (e) => { dragState.active = true; dragState.lastX = e.clientX; dragState.lastY = e.clientY; };
    const onPointerUp = () => { dragState.active = false; };
    const onPointerMove = (e) => {
      const rect = renderer.domElement.getBoundingClientRect();
      if (dragState.active) {
        const dx = e.clientX - dragState.lastX;
        const dy = e.clientY - dragState.lastY;
        group.rotation.y += dx * 0.006;
        group.rotation.x = Math.max(-0.5, Math.min(0.5, group.rotation.x + dy * 0.006));
        dragState.lastX = e.clientX;
        dragState.lastY = e.clientY;
      }
      pointerNdc.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      pointerNdc.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointerNdc, camera);
      const hits = raycaster.intersectObjects(Object.values(nodeMeshes).map((m) => m.core));
      const newHover = hits.length ? hits[0].object.userData.nodeId : null;
      if (newHover !== hoveredId) {
        hoveredId = newHover;
        renderer.domElement.style.cursor = newHover ? 'pointer' : dragState.active ? 'grabbing' : 'grab';
        stateRef.current.onHover && stateRef.current.onHover(newHover);
      }
    };
    const onClick = () => { if (hoveredId) stateRef.current.onSelectNode(hoveredId); };
    const onWheel = (e) => {
      e.preventDefault();
      camera.position.z = Math.max(7, Math.min(20, camera.position.z + e.deltaY * 0.01));
    };

    const dom = renderer.domElement;
    dom.style.cursor = 'grab';
    dom.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('pointerup', onPointerUp);
    dom.addEventListener('pointermove', onPointerMove);
    dom.addEventListener('click', onClick);
    dom.addEventListener('wheel', onWheel, { passive: false });

    const onResize = () => {
      const w = mount.clientWidth, h = mount.clientHeight;
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h);
    };
    window.addEventListener('resize', onResize);

    let raf;
    const clock = new THREE.Clock();
    const animate = () => {
      const t = clock.getElapsedTime();
      if (!dragState.active) group.rotation.y += 0.0012;
      particles.rotation.y += 0.0004;

      Object.values(nodeMeshes).forEach((m) => {
        m.group.position.y = m.basePos.y + Math.sin(t * 0.6 + m.phase) * 0.06;
        if (m.core.userData.pulsing) {
          const s = 1 + Math.sin(t * 6 + m.phase) * 0.14;
          m.core.scale.setScalar(s);
          m.halo.scale.setScalar(s * (1.15 + Math.sin(t * 6 + m.phase) * 0.1));
        }
      });

      // traveling incident pulses
      stateRef.current.pulses = (stateRef.current.pulses || []).filter((p) => {
        const elapsed = performance.now() - p.start;
        const tt = Math.min(1, elapsed / p.duration);
        p.mesh.position.lerpVectors(p.from, p.to, tt);
        p.mesh.material.opacity = 0.9 * (1 - tt * 0.5);
        if (tt >= 1) { group.remove(p.mesh); p.mesh.geometry.dispose(); p.mesh.material.dispose(); return false; }
        return true;
      });

      // camera dolly toward root during incident
      const targetZ = stateRef.current.zoomTarget != null ? stateRef.current.zoomTarget : 13;
      if (!dragState.active) camera.position.z += (targetZ - camera.position.z) * 0.03;

      renderer.render(scene, camera);
      raf = requestAnimationFrame(animate);
    };
    animate();

    stateRef.current.nodeMeshes = nodeMeshes;
    stateRef.current.edgeMeshes = edgeMeshes;
    stateRef.current.group = group;
    stateRef.current.spawnPulse = (fromId, toId, color) => {
      const from = nodeMeshes[fromId].basePos.clone();
      const to = nodeMeshes[toId].basePos.clone();
      const mesh = new THREE.Mesh(
        new THREE.SphereGeometry(0.12, 10, 10),
        new THREE.MeshBasicMaterial({ color: new THREE.Color(color), transparent: true, opacity: 0.9, blending: THREE.AdditiveBlending, depthWrite: false })
      );
      mesh.position.copy(from);
      group.add(mesh);
      stateRef.current.pulses = stateRef.current.pulses || [];
      stateRef.current.pulses.push({ mesh, from, to, start: performance.now(), duration: 520 });
    };

    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener('resize', onResize);
      window.removeEventListener('pointerup', onPointerUp);
      dom.removeEventListener('pointerdown', onPointerDown);
      dom.removeEventListener('pointermove', onPointerMove);
      dom.removeEventListener('click', onClick);
      dom.removeEventListener('wheel', onWheel);
      mount.removeChild(dom);
      renderer.dispose();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // hover -> parent tooltip state
  const [hoveredId, setHoveredId] = useState(null);
  useEffect(() => { stateRef.current.onHover = setHoveredId; }, []);
  useEffect(() => { stateRef.current.onSelectNode = onSelectNode; }, [onSelectNode]);

  // sync status -> materials
  useEffect(() => {
    const meshes = stateRef.current.nodeMeshes;
    if (!meshes) return;
    Object.entries(meshes).forEach(([id, m]) => {
      const status = nodeStatus[id] || 'healthy';
      const color = new THREE.Color(STATUS_COLOR[status]);
      m.core.material.color = color;
      m.halo.material.color = color;
      m.halo.material.opacity = status === 'healthy' ? 0.18 : 0.34;
      m.core.userData.pulsing = status !== 'healthy';
      if (!m.core.userData.pulsing) { m.core.scale.setScalar(1); m.halo.scale.setScalar(1); }
      m.core.material.color.multiplyScalar(id === selectedNodeId ? 1.4 : 1);
    });
  }, [nodeStatus, selectedNodeId]);

  // dolly toward root while incident is active
  useEffect(() => {
    stateRef.current.zoomTarget = incidentActive ? 9.5 : 13;
  }, [incidentActive, rootNodeId]);

  const hoveredNode = NODES.find((n) => n.id === hoveredId);

  return (
    <div className="relative w-full h-full">
      <div ref={mountRef} className="w-full h-full" />
      <div className="absolute top-3 left-3 flex flex-col gap-1.5 pointer-events-none">
        {['healthy', 'degraded', 'critical'].map((s) => (
          <div key={s} className="flex items-center gap-2">
            <span style={{ width: 7, height: 7, borderRadius: 999, background: STATUS_COLOR[s], boxShadow: `0 0 6px ${STATUS_COLOR[s]}` }} />
            <span className="ares-mono text-xs uppercase tracking-wider" style={{ color: COLORS.textDim }}>{s}</span>
          </div>
        ))}
      </div>
      <div className="absolute bottom-3 right-3 ares-mono text-xs" style={{ color: COLORS.textDim }}>
        drag to orbit &middot; scroll to zoom
      </div>
      {hoveredNode && (
        <div className="absolute top-3 right-3 ares-glass rounded-lg px-3 py-2 pointer-events-none">
          <div className="ares-mono text-xs" style={{ color: COLORS.cyan }}>{hoveredNode.tier.toUpperCase()}</div>
          <div className="text-sm font-medium">{hoveredNode.name}</div>
        </div>
      )}
    </div>
  );
});

/* =====================================================================
   Component 2 — Glassmorphic Incident Telemetry Card
   ===================================================================== */

function MetricRow({ icon: Icon, label, value, unit, pct, color }) {
  return (
    <div className="flex items-center gap-3">
      <Icon size={14} style={{ color }} />
      <div className="flex-1">
        <div className="flex items-baseline justify-between">
          <span className="text-xs" style={{ color: COLORS.textDim }}>{label}</span>
          <span className="ares-mono text-sm font-medium">{value}<span style={{ color: COLORS.textDim }}>{unit}</span></span>
        </div>
        <div className="h-1 rounded-full mt-1 overflow-hidden" style={{ background: 'rgba(255,255,255,0.07)' }}>
          <div className="h-full rounded-full transition-all duration-700" style={{ width: `${Math.min(100, pct)}%`, background: color, boxShadow: `0 0 8px ${color}` }} />
        </div>
      </div>
    </div>
  );
}

function TelemetryCard({ node, status, metrics }) {
  const color = STATUS_COLOR[status];
  return (
    <div
      className="ares-glass rounded-2xl p-4"
      style={{ boxShadow: status === 'critical' ? `0 0 0 1px ${color}55, 0 0 28px ${color}33` : status === 'degraded' ? `0 0 0 1px ${color}44, 0 0 16px ${color}22` : 'none' }}
    >
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          <Activity size={14} style={{ color }} />
          <span className="ares-display text-sm font-semibold tracking-tight">Telemetry</span>
        </div>
        <span
          className="ares-mono uppercase tracking-widest px-2 py-0.5 rounded-full"
          style={{ color, background: `${color}1A`, border: `1px solid ${color}55`, fontSize: 10 }}
        >
          {status}
        </span>
      </div>

      {node ? (
        <>
          <div className="text-xs mb-3" style={{ color: COLORS.textDim }}>
            <span className="ares-mono">{node.id}</span> &middot; {node.tier}
          </div>
          <div className="flex flex-col gap-3">
            <MetricRow icon={Cpu} label="CPU" value={metrics.cpu.toFixed(0)} unit="%" pct={metrics.cpu} color={color} />
            <MetricRow icon={Database} label="Memory" value={metrics.mem.toFixed(0)} unit="%" pct={metrics.mem} color={color} />
            <MetricRow icon={Zap} label="Latency" value={metrics.latency.toFixed(0)} unit="ms" pct={(metrics.latency / 300) * 100} color={color} />
            <MetricRow icon={ShieldAlert} label="Error rate" value={metrics.error.toFixed(1)} unit="%" pct={metrics.error * 2} color={color} />
          </div>
        </>
      ) : (
        <div className="text-sm py-6 text-center" style={{ color: COLORS.textDim }}>
          Select a node or inject an incident to inspect live telemetry.
        </div>
      )}
    </div>
  );
}

/* =====================================================================
   Component 3 — Remediation Control HUD
   ===================================================================== */

function ConfidenceGauge({ value, color }) {
  const data = [{ name: 'confidence', value, fill: color }];
  return (
    <div className="relative" style={{ width: 120, height: 120 }}>
      <RadialBarChart width={120} height={120} cx={60} cy={60} innerRadius={44} outerRadius={56} barSize={9} data={data} startAngle={90} endAngle={-270}>
        <PolarAngleAxis type="number" domain={[0, 100]} angleAxisId={0} tick={false} />
        <RadialBar background={{ fill: 'rgba(255,255,255,0.07)' }} dataKey="value" cornerRadius={9} clockWise />
      </RadialBarChart>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="ares-mono text-xl font-semibold" style={{ color }}>{value}%</span>
        <span className="uppercase tracking-widest" style={{ color: COLORS.textDim, fontSize: 9 }}>confidence</span>
      </div>
    </div>
  );
}

function RemediationHUD({ recommendation, phase, onExecute, onConfirm, onCancel }) {
  const color = recommendation ? COLORS.emerald : COLORS.textDim;
  return (
    <div className="ares-glass rounded-2xl p-4 flex flex-col gap-4">
      <div className="flex items-center gap-2">
        <Radio size={14} style={{ color: COLORS.emerald }} className={phase === 'executing' ? 'animate-pulse' : ''} />
        <span className="ares-display text-sm font-semibold tracking-tight">Remediation Control</span>
      </div>

      {!recommendation && (
        <div className="text-sm py-4 text-center" style={{ color: COLORS.textDim }}>
          PPO agent idle. No action recommended.
        </div>
      )}

      {recommendation && (
        <div className="flex items-center gap-4">
          <ConfidenceGauge value={recommendation.confidence} color={COLORS.emerald} />
          <div className="flex-1">
            <div className="text-[10px] uppercase tracking-widest mb-1" style={{ color: COLORS.textDim, fontSize: 10 }}>Recommended action</div>
            <div className="ares-display text-base font-semibold mb-1">{recommendation.action}</div>
            <div className="ares-mono text-xs" style={{ color: COLORS.textDim }}>target: {recommendation.target}</div>
          </div>
        </div>
      )}

      {recommendation && phase === 'recommended' && (
        <button
          onClick={onExecute}
          className="ares-exec-btn w-full rounded-xl py-2.5 font-medium ares-display transition-transform"
          style={{ background: `linear-gradient(135deg, ${COLORS.emerald}, ${COLORS.cyan})`, color: '#04160F' }}
        >
          Execute Remediation
        </button>
      )}

      {phase === 'arming' && (
        <div className="rounded-xl p-3 flex items-center justify-between" style={{ background: `${COLORS.amber}14`, border: `1px solid ${COLORS.amber}55` }}>
          <span className="text-xs" style={{ color: COLORS.amber }}>Confirm production action?</span>
          <div className="flex gap-2">
            <button onClick={onCancel} className="text-xs px-3 py-1 rounded-lg" style={{ color: COLORS.textDim, border: '1px solid rgba(255,255,255,0.12)' }}>Cancel</button>
            <button onClick={onConfirm} className="text-xs px-3 py-1 rounded-lg font-medium" style={{ background: COLORS.amber, color: '#1A1200' }}>Confirm</button>
          </div>
        </div>
      )}

      {phase === 'executing' && (
        <div className="rounded-xl p-3 flex items-center gap-3" style={{ background: 'rgba(255,255,255,0.04)' }}>
          <div className="ares-mono text-xs" style={{ color: COLORS.cyan }}>Executing on cluster</div>
          <div className="flex gap-1">
            {[0, 1, 2].map((i) => (
              <span key={i} className="inline-block rounded-full" style={{ width: 5, height: 5, background: COLORS.cyan, animation: `blink 1s ${i * 0.15}s infinite` }} />
            ))}
          </div>
        </div>
      )}

      {phase === 'success' && (
        <div className="rounded-xl p-3 flex items-center gap-2" style={{ background: `${COLORS.emerald}14`, border: `1px solid ${COLORS.emerald}55` }}>
          <CheckCircle2 size={16} style={{ color: COLORS.emerald }} />
          <span className="text-xs" style={{ color: COLORS.emerald }}>Remediation executed. Service recovering.</span>
        </div>
      )}
    </div>
  );
}

function RagMatchCard({ match }) {
  return (
    <div className="ares-glass rounded-2xl p-4">
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          <TerminalIcon size={14} style={{ color: COLORS.cyan }} />
          <span className="ares-display text-sm font-semibold tracking-tight">Runbook Match</span>
        </div>
        {match && <span className="ares-mono text-xs" style={{ color: COLORS.cyan }}>{(match.similarity * 100).toFixed(0)}% sim</span>}
      </div>
      {match ? (
        <>
          <div className="text-sm font-medium mb-2">{match.title}</div>
          <ul className="flex flex-col gap-1.5">
            {match.steps.map((s, i) => (
              <li key={i} className="text-xs flex gap-2" style={{ color: COLORS.textDim }}>
                <span className="ares-mono" style={{ color: COLORS.cyan }}>{String(i + 1).padStart(2, '0')}</span>
                {s}
              </li>
            ))}
          </ul>
        </>
      ) : (
        <div className="text-sm py-4 text-center" style={{ color: COLORS.textDim }}>
          No active incident. FAISS index idle.
        </div>
      )}
    </div>
  );
}

/* =====================================================================
   Terminal log stream
   ===================================================================== */

function TerminalStream({ lines }) {
  const endRef = useRef(null);
  useEffect(() => { endRef.current && endRef.current.scrollIntoView({ behavior: 'smooth' }); }, [lines]);

  const colorFor = (l) => (l.level === 'error' ? COLORS.crimson : l.level === 'warn' ? COLORS.amber : l.level === 'success' ? COLORS.emerald : COLORS.cyan);

  return (
    <div className="ares-glass rounded-2xl p-4 flex flex-col" style={{ height: 190 }}>
      <div className="flex items-center gap-2 mb-2">
        <TerminalIcon size={13} style={{ color: COLORS.textDim }} />
        <span className="ares-mono text-xs uppercase tracking-widest" style={{ color: COLORS.textDim }}>ares://event-stream</span>
      </div>
      <div className="flex-1 overflow-y-auto ares-mono text-xs flex flex-col gap-1 pr-2">
        {lines.map((l, i) => (
          <div key={i}>
            <span style={{ color: 'rgba(255,255,255,0.3)' }}>{l.ts}</span>{' '}
            <span style={{ color: colorFor(l) }}>[{l.level.toUpperCase()}]</span>{' '}
            <span style={{ color: 'rgba(255,255,255,0.85)' }}>{l.text}</span>
          </div>
        ))}
        <div ref={endRef} />
      </div>
    </div>
  );
}

/* =====================================================================
   Root dashboard
   ===================================================================== */

function nowTs() {
  const d = new Date();
  return d.toTimeString().slice(0, 8);
}

export default function AresDashboard() {
  const [nodeStatus, setNodeStatus] = useState({});
  const [selectedNodeId, setSelectedNodeId] = useState(null);
  const [rootNodeId, setRootNodeId] = useState(null);
  const [incidentActive, setIncidentActive] = useState(false);
  const [lines, setLines] = useState([{ ts: nowTs(), level: 'info', text: 'ARES event stream connected. 12 services monitored.' }]);
  const [recommendation, setRecommendation] = useState(null);
  const [ragMatch, setRagMatch] = useState(null);
  const [phase, setPhase] = useState('idle');
  const [soundOn, setSoundOn] = useState(true);

  const timeouts = useRef([]);
  const soundOnRef = useRef(true);
  const synthRef = useRef(null);
  const graphRef = useRef(null);

  useEffect(() => { soundOnRef.current = soundOn; }, [soundOn]);
  useEffect(() => () => timeouts.current.forEach(clearTimeout), []);

  const ensureSynth = () => {
    if (!synthRef.current) {
      synthRef.current = new Tone.Synth({ oscillator: { type: 'triangle' }, envelope: { attack: 0.005, decay: 0.12, sustain: 0.03, release: 0.25 } }).toDestination();
    }
    return synthRef.current;
  };
  const playNote = async (note, duration = '16n') => {
    if (!soundOnRef.current) return;
    try {
      if (Tone.context.state !== 'running') await Tone.start();
      ensureSynth().triggerAttackRelease(note, duration);
    } catch (e) { /* audio unavailable, fail silently */ }
  };

  const log = (level, text) => setLines((prev) => [...prev.slice(-40), { ts: nowTs(), level, text }]);

  const selectedNode = NODES.find((n) => n.id === selectedNodeId);
  const displayNode = selectedNode || (rootNodeId ? NODES.find((n) => n.id === rootNodeId) : null);
  const displayStatus = displayNode ? (nodeStatus[displayNode.id] || 'healthy') : 'healthy';
  const displayMetrics = displayNode
    ? (() => {
        const base = BASE_METRICS[displayNode.id];
        if (displayStatus === 'critical') return { cpu: 94, mem: 88, latency: 240, error: 32 };
        if (displayStatus === 'degraded') return { cpu: 68, mem: 60, latency: 95, error: 6 };
        return base;
      })()
    : null;

  const injectIncident = useCallback(() => {
    timeouts.current.forEach(clearTimeout);
    timeouts.current = [];

    const root = 'db-1';
    setRootNodeId(root);
    setIncidentActive(true);
    setSelectedNodeId(null);
    setRecommendation(null);
    setPhase('idle');
    setRagMatch(null);
    setNodeStatus({});
    playNote('A2', '8n');
    log('error', `Anomaly detected on ${NODE_NAME[root]} — GAT localization running...`);

    const cascade = computeUpstreamCascade(root);
    cascade.forEach((step, i) => {
      const t = setTimeout(() => {
        setNodeStatus((prev) => ({ ...prev, [step.id]: step.hop === 0 || step.hop === 1 ? 'critical' : 'degraded' }));
        if (step.via && graphRef.current) graphRef.current.spawnPulse(step.id, step.via, step.hop <= 1 ? COLORS.crimson : COLORS.amber);
        log(step.hop === 0 ? 'error' : 'warn', step.hop === 0
          ? `Root cause localized: ${NODE_NAME[step.id]} (GAT confidence 0.87)`
          : `Cascade hop ${step.hop}: impact propagating to ${NODE_NAME[step.id]}`);
        playNote(step.hop === 0 ? 'A3' : 'E5', '32n');

        if (i === cascade.length - 1) {
          const t2 = setTimeout(() => {
            setRagMatch(RUNBOOKS.db_connection);
            log('info', `RAG match: "${RUNBOOKS.db_connection.title}" (sim 0.91)`);
            const t3 = setTimeout(() => {
              setRecommendation({ action: 'Scale up replicas', target: NODE_NAME[root], confidence: 87 });
              setPhase('recommended');
              log('success', 'PPO agent recommends: scale up replicas (confidence 0.87)');
            }, 500);
            timeouts.current.push(t3);
          }, 400);
          timeouts.current.push(t2);
        }
      }, i * 550);
      timeouts.current.push(t);
    });
  }, []);

  const executeRemediation = () => setPhase('arming');
  const cancelRemediation = () => setPhase('recommended');
  const confirmRemediation = () => {
    setPhase('executing');
    log('info', 'Executing remediation on cluster...');
    const t = setTimeout(() => {
      setPhase('success');
      playNote('C5', '8n');
      const t2 = setTimeout(() => playNote('E5', '8n'), 120);
      timeouts.current.push(t2);
      log('success', `${NODE_NAME[rootNodeId]} scaled to 5 replicas. Error rate recovering.`);
      const t3 = setTimeout(() => {
        setNodeStatus({});
        setIncidentActive(false);
        log('info', 'All services nominal.');
      }, 2600);
      timeouts.current.push(t3);
    }, 1300);
    timeouts.current.push(t);
  };

  const reset = () => {
    timeouts.current.forEach(clearTimeout);
    timeouts.current = [];
    setNodeStatus({}); setIncidentActive(false); setRootNodeId(null);
    setSelectedNodeId(null); setRecommendation(null); setRagMatch(null); setPhase('idle');
    log('info', 'System reset. All services nominal.');
  };

  const activeIncidents = incidentActive ? 1 : 0;

  return (
    <div className="relative w-full min-h-screen text-white ares-grid-bg" style={{ background: COLORS.bg }}>
      <style>{`
        @keyframes blink { 0%,100% { opacity: 1; } 50% { opacity: 0.15; } }
        .ares-mono { font-family: 'JetBrains Mono', ui-monospace, 'SFMono-Regular', monospace; }
        .ares-display { font-family: 'Space Grotesk', Inter, ui-sans-serif, sans-serif; letter-spacing: -0.01em; }
        .ares-glass { background: rgba(255,255,255,0.035); border: 1px solid rgba(255,255,255,0.08); backdrop-filter: blur(18px); -webkit-backdrop-filter: blur(18px); }
        .ares-grid-bg { background-image: linear-gradient(rgba(255,255,255,0.035) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.035) 1px, transparent 1px); background-size: 44px 44px; }
        .ares-exec-btn:active { transform: scale(0.98); }
      `}</style>

      {/* ambient glow */}
      <div className="pointer-events-none absolute" style={{ top: -160, left: -160, width: 420, height: 420, background: COLORS.cyan, opacity: 0.08, filter: 'blur(140px)', borderRadius: 999 }} />
      <div className="pointer-events-none absolute" style={{ bottom: -160, right: -160, width: 420, height: 420, background: COLORS.emerald, opacity: 0.07, filter: 'blur(140px)', borderRadius: 999 }} />

      {/* header */}
      <div className="relative flex items-center justify-between px-6 py-4" style={{ borderBottom: '1px solid rgba(255,255,255,0.07)' }}>
        <div className="flex items-center gap-3">
          <Network size={20} style={{ color: COLORS.cyan }} />
          <div>
            <div className="ares-display text-lg font-bold tracking-tight leading-none">ARES</div>
            <div style={{ color: COLORS.textDim, fontSize: 11 }}>Autonomous Resilience &amp; Engineering System</div>
          </div>
        </div>

        <div className="flex items-center gap-6">
          <div className="ares-mono text-xs" style={{ color: COLORS.textDim }}>
            NODES <span style={{ color: 'white' }}>12</span>
          </div>
          <div className="ares-mono text-xs" style={{ color: COLORS.textDim }}>
            INCIDENTS <span style={{ color: activeIncidents ? COLORS.crimson : COLORS.emerald }}>{activeIncidents}</span>
          </div>
          <button onClick={() => setSoundOn((s) => !s)} className="p-2 rounded-lg" style={{ background: 'rgba(255,255,255,0.05)' }}>
            {soundOn ? <Volume2 size={14} style={{ color: COLORS.textDim }} /> : <VolumeX size={14} style={{ color: COLORS.textDim }} />}
          </button>
          <button onClick={reset} className="flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs" style={{ background: 'rgba(255,255,255,0.05)', color: COLORS.textDim }}>
            <RotateCcw size={13} /> Reset
          </button>
          <button
            onClick={injectIncident}
            disabled={incidentActive}
            className="px-4 py-2 rounded-lg text-xs font-semibold ares-display"
            style={{ background: incidentActive ? 'rgba(255,255,255,0.06)' : `${COLORS.crimson}1A`, border: `1px solid ${COLORS.crimson}66`, color: incidentActive ? COLORS.textDim : COLORS.crimson, opacity: incidentActive ? 0.6 : 1 }}
          >
            Inject Incident
          </button>
        </div>
      </div>

      {/* main grid */}
      <div className="relative grid grid-cols-12 gap-4 p-4">
        <div className="col-span-8 ares-glass rounded-2xl overflow-hidden" style={{ height: 540 }}>
          <Node3DGraph
            ref={graphRef}
            nodeStatus={nodeStatus}
            selectedNodeId={selectedNodeId}
            incidentActive={incidentActive}
            rootNodeId={rootNodeId}
            onSelectNode={setSelectedNodeId}
          />
        </div>

        <div className="col-span-4 flex flex-col gap-4">
          <TelemetryCard node={displayNode} status={displayStatus} metrics={displayMetrics || BASE_METRICS['fe-1']} />
          <RagMatchCard match={ragMatch} />
          <RemediationHUD
            recommendation={recommendation}
            phase={phase}
            onExecute={executeRemediation}
            onConfirm={confirmRemediation}
            onCancel={cancelRemediation}
          />
        </div>

        <div className="col-span-12">
          <TerminalStream lines={lines} />
        </div>
      </div>
    </div>
  );
}