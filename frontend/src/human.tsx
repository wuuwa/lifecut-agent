import { Canvas, useFrame, useLoader, useThree } from "@react-three/fiber";
import { type RefObject, useEffect, useMemo, useRef } from "react";
import {
  BufferAttribute, Color, Group, MathUtils, Matrix3, Mesh, Raycaster, ShaderMaterial, Vector2, Vector3,
} from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { bodyAnchors, type BodyMetric, metricAtSurface } from "./body-map";
import type { BodyView } from "./stage";

const keys = Object.keys(bodyAnchors) as BodyMetric[];
const asset = import.meta.env.BASE_URL + "models/makehuman-d2.glb";

const vertexShader = `
  attribute float aArea;
  uniform float uSelected;
  varying vec3 surface;
  varying vec3 surfaceNormal;
  varying vec3 viewDirection;
  varying float highlight;
  void main() {
    vec4 view = modelViewMatrix * vec4(position, 1.);
    surface = position;
    surfaceNormal = normalize(normalMatrix * normal);
    viewDirection = normalize(-view.xyz);
    highlight = uSelected < -.5 ? 0. : 1. - smoothstep(.2, .6, abs(aArea - uSelected));
    gl_Position = projectionMatrix * view;
  }
`;

const fragmentShader = `
  varying vec3 surface;
  varying vec3 surfaceNormal;
  varying vec3 viewDirection;
  varying float highlight;
  vec3 thermal(float t) {
    t = clamp(t, 0., 1.);
    vec3 indigo = vec3(.09, .045, .25);
    vec3 plum = vec3(.40, .055, .39);
    vec3 ember = vec3(.83, .14, .18);
    vec3 orange = vec3(.97, .49, .10);
    vec3 gold = vec3(1., .86, .48);
    if (t < .25) return mix(indigo, plum, t / .25);
    if (t < .52) return mix(plum, ember, (t - .25) / .27);
    if (t < .78) return mix(ember, orange, (t - .52) / .26);
    return mix(orange, gold, (t - .78) / .22);
  }
  void main() {
    float f = max(dot(normalize(surfaceNormal), normalize(viewDirection)), 0.);
    float core = exp(-pow(surface.x * 2.2, 2.) - pow((surface.y - .56) * 1.25, 2.));
    float head = exp(-pow(surface.x * 3.8, 2.) - pow((surface.y - 1.38) * 2.8, 2.));
    float legs = exp(-pow(surface.x * 2.4, 2.) - pow((surface.y + .5) * 1.4, 2.));
    float heat = .10 + core * .72 + head * .39 + legs * .23;
    float light = .48 + .52 * max(dot(normalize(surfaceNormal), normalize(vec3(.35, .6, .75))), 0.);
    vec3 warm = thermal(heat) * light;
    warm += vec3(.90, .33, .13) * pow(1. - f, 2.8) * .52;
    warm += vec3(.95, .74, .38) * smoothstep(.95, .995, abs(sin(heat * 28.))) * .12;
    warm = mix(warm, vec3(1., .83, .50) * (.65 + .35 * light), highlight * .73);
    gl_FragColor = vec4(warm, 1.);
  }
`;

type Props = {
  view: RefObject<BodyView>;
  requestDraw: RefObject<(() => void) | null>;
  autoRotate: boolean;
  selected?: string;
  reducedMotion: boolean;
  overlay: RefObject<HTMLDivElement | null>;
  onPick: (metric: BodyMetric) => void;
  onBlank: () => void;
  onReady: () => void;
  onFallback: () => void;
};

function MeshBody({view, requestDraw, autoRotate, selected, reducedMotion, overlay, onPick, onBlank, onReady}: Props) {
  const {scene} = useLoader(GLTFLoader, asset);
  const gltfMesh = useMemo(() => {
    let result: Mesh | undefined;
    scene.traverse(node => { if (node instanceof Mesh) result = node; });
    if (!result) throw new Error("人体资源缺少网格");
    return result;
  }, [scene]);
  const geometry = useMemo(() => {
    const copy = gltfMesh.geometry.clone();
    const vertices = copy.getAttribute("position");
    const areas = new Float32Array(vertices.count);
    for (let i = 0; i < vertices.count; i++) areas[i] = keys.indexOf(metricAtSurface(vertices.getX(i), vertices.getY(i)));
    copy.setAttribute("aArea", new BufferAttribute(areas, 1));
    return copy;
  }, [gltfMesh]);
  const material = useMemo(() => new ShaderMaterial({
    uniforms: {uSelected: {value: -1}}, vertexShader, fragmentShader, toneMapped: false,
  }), []);
  const group = useRef<Group>(null);
  const mesh = useRef<Mesh>(null);
  const {camera, gl, size, invalidate} = useThree();
  const actions = useRef({onPick, onBlank});
  useEffect(() => { actions.current = {onPick, onBlank}; }, [onPick, onBlank]);
  useEffect(() => {
    const canvas = gl.domElement;
    const ray = new Raycaster(), ndc = new Vector2();
    let start: {x: number; y: number} | undefined;
    function press(event: PointerEvent) {
      start = {x: event.clientX, y: event.clientY};
    }
    function pick(event: MouseEvent) {
      if (event.button !== 0 || !mesh.current ||
          start && Math.hypot(event.clientX - start.x, event.clientY - start.y) > 5) return;
      const bounds = canvas.getBoundingClientRect();
      camera.updateMatrixWorld();
      mesh.current.updateWorldMatrix(true, false);
      // The source mesh has mirrored edges at x=0. Sample the adjacent pixel if a ray lands exactly on a seam.
      for (const dx of [0, -1.5, 1.5]) {
        ndc.set((event.clientX - bounds.left + dx) / bounds.width * 2 - 1,
                1 - (event.clientY - bounds.top) / bounds.height * 2);
        ray.setFromCamera(ndc, camera);
        const hit = ray.intersectObject(mesh.current, false)[0];
        if (hit) {
          const local = mesh.current.worldToLocal(hit.point);
          actions.current.onPick(metricAtSurface(local.x, local.y));
          return;
        }
      }
      actions.current.onBlank();
    }
    canvas.addEventListener("pointerdown", press);
    canvas.addEventListener("click", pick);
    return () => {
      canvas.removeEventListener("pointerdown", press);
      canvas.removeEventListener("click", pick);
    };
  }, [camera, gl]);
  const scratch = useMemo(() => ({
    point: new Vector3(), normal: new Vector3(), view: new Vector3(), projected: new Vector3(), matrix: new Matrix3(),
  }), []);
  const guide = useRef<{line: SVGGElement; label: HTMLElement; path: SVGPathElement; dot: SVGCircleElement;
    x: number; y: number; visible: boolean}[]>([]);
  useEffect(() => {
    requestDraw.current = invalidate;
    return () => { requestDraw.current = null; };
  }, [requestDraw, invalidate]);
  useEffect(() => {
    invalidate();
  }, [autoRotate, selected, size, reducedMotion, invalidate]);
  useEffect(() => {
    guide.current = keys.map(key => ({
      line: overlay.current!.querySelector<SVGGElement>(`[data-line="${key}"]`)!,
      label: overlay.current!.querySelector<HTMLElement>(`[data-anchor="${key}"]`)!,
      path: overlay.current!.querySelector<SVGPathElement>(`[data-line="${key}"] path`)!,
      dot: overlay.current!.querySelector<SVGCircleElement>(`[data-line="${key}"] circle`)!,
      x: 0, y: 0, visible: false,
    }));
    function measure() {
      for (const entry of guide.current) {
        entry.x = entry.label.offsetLeft;
        entry.y = entry.label.offsetTop;
        entry.visible = entry.label.offsetWidth > 0;
      }
      invalidate();
    }
    const observer = new ResizeObserver(measure);
    if (overlay.current) observer.observe(overlay.current);
    measure();
    onReady();
    return () => observer.disconnect();
  }, [overlay, invalidate, onReady]);
  useEffect(() => () => {geometry.dispose(); material.dispose();}, [geometry, material]);

  useFrame((_, delta) => {
    const body = group.current;
    if (!body) return;
    const pose = view.current;
    const rotating = autoRotate && !pose.interacting;
    if (rotating) pose.yaw += Math.min(delta, .05) * (2 * Math.PI / 36);
    const step = reducedMotion ? 1 : .28;
    body.rotation.y = MathUtils.lerp(body.rotation.y, pose.yaw, step);
    body.rotation.x = MathUtils.lerp(body.rotation.x, pose.tilt, step);
    const scale = MathUtils.lerp(body.scale.x, pose.zoom, step);
    body.scale.setScalar(scale);
    body.updateMatrixWorld(true);
    material.uniforms.uSelected.value = keys.indexOf(selected as BodyMetric);
    const {point, normal, view: towardCamera, projected, matrix} = scratch;
    matrix.getNormalMatrix(body.matrixWorld);
    guide.current.forEach(({line, label, path, dot, x: sx, y: sy, visible}, index) => {
      const anchor = bodyAnchors[keys[index]];
      point.set(anchor.point[0], anchor.point[1], anchor.point[2]).applyMatrix4(body.matrixWorld);
      normal.set(anchor.normal[0], anchor.normal[1], anchor.normal[2]).applyMatrix3(matrix).normalize();
      towardCamera.copy(camera.position).sub(point).normalize();
      projected.copy(point).project(camera);
      const visibility = MathUtils.smoothstep(normal.dot(towardCamera), -.15, .45);
      const x = (projected.x + 1) * size.width / 2, y = (1 - projected.y) * size.height / 2;
      const elbow = sx + (x - sx) * .53;
      line.style.opacity = visible && projected.z < 1 ? String(visibility) : "0";
      label.style.setProperty("--facing", String(.58 + .42 * visibility));
      path.setAttribute("d", `M${sx},${sy} H${elbow} L${x},${y}`);
      dot.setAttribute("cx", String(x));
      dot.setAttribute("cy", String(y));
    });
    if (rotating || Math.abs(body.rotation.y - pose.yaw) + Math.abs(body.rotation.x - pose.tilt) + Math.abs(scale - pose.zoom) > .001)
      invalidate();
  });

  return <group ref={group}>
    <mesh ref={mesh} geometry={geometry} material={material}/>
  </group>;
}

export default function Human(props: Props) {
  return <Canvas camera={{position: [0, 0, 8.35], fov: 32, near: .1, far: 40}}
    dpr={[1, 1.5]} frameloop="demand" resize={{scroll: false}}
    onCreated={({gl}) => gl.setClearColor(new Color(0), 0)}>
    <ContextRecovery onFallback={props.onFallback}/>
    <MeshBody {...props}/>
  </Canvas>;
}

function ContextRecovery({onFallback}: Pick<Props, "onFallback">) {
  const {gl} = useThree();
  useEffect(() => {
    const canvas = gl.domElement;
    canvas.addEventListener("webglcontextlost", onFallback);
    return () => canvas.removeEventListener("webglcontextlost", onFallback);
  }, [gl, onFallback]);
  return null;
}
