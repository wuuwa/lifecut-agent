import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { useEffect, useMemo, useRef, useState } from "react";
import { CatmullRomCurve3, Group, LatheGeometry, MathUtils, MeshStandardMaterial, Quaternion, Vector2, Vector3 } from "three";

type Segment = [number[], number[], number, number];
const VEINS: Segment[] = [
  [[-0.46, 1.75, 0], [-0.62, 1.18, 0], .14, .106],
  [[-0.62, 1.18, 0], [-0.71, .68, .03], .105, .059],
  [[.46, 1.75, 0], [.62, 1.18, 0], .14, .106],
  [[.62, 1.18, 0], [.71, .68, .03], .105, .059],
  [[-.22, .91, 0], [-.25, .21, .025], .203, .127],
  [[.22, .91, 0], [.25, .21, .025], .203, .127],
  [[-.25, .21, .025], [-.29, -.47, 0], .139, .075],
  [[.25, .21, .025], [.29, -.47, 0], .139, .075],
];

function Limb({segment, material}: {segment: Segment; material: MeshStandardMaterial}) {
  const [start, end, wide, narrow] = segment;
  const a = new Vector3(...start), b = new Vector3(...end);
  const midpoint = a.clone().add(b).multiplyScalar(0.5);
  const q = new Quaternion().setFromUnitVectors(new Vector3(0, 1, 0), a.clone().sub(b).normalize());
  return <group position={midpoint} quaternion={q}>
    <mesh material={material}><cylinderGeometry args={[wide, narrow, a.distanceTo(b), 32]}/></mesh>
  </group>;
}
function Body({angle, zoom, tilt}: {angle: number; zoom: number; tilt: number}) {
  const body = useRef<Group>(null);
  const {camera, invalidate} = useThree();
  const [reducedMotion, setReducedMotion] = useState(() => matchMedia("(prefers-reduced-motion: reduce)").matches);
  useEffect(() => {
    const media = matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setReducedMotion(media.matches);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  useEffect(() => { invalidate(); }, [angle, zoom, tilt, invalidate]);
  useFrame(() => {
    if (!body.current) return;
    const step = reducedMotion ? 1 : .22;
    body.current.rotation.y = MathUtils.lerp(body.current.rotation.y, angle, step);
    body.current.rotation.x = MathUtils.lerp(body.current.rotation.x, tilt, step);
    if ("zoom" in camera) {
      camera.zoom = MathUtils.lerp(camera.zoom, zoom, step);
      camera.updateProjectionMatrix();
    }
    if (Math.abs(body.current.rotation.y - angle) + Math.abs(body.current.rotation.x - tilt) +
        ("zoom" in camera ? Math.abs(camera.zoom - zoom) : 0) > .002) invalidate();
  });
  const material = useMemo(() => new MeshStandardMaterial({color: "#829c96", roughness: .56, metalness: .28}), []);
  const core = useMemo(() => {
    const points = [[0,.68],[.2,.70],[.36,.81],[.39,.99],[.308,1.18],[.32,1.34],[.44,1.56],[.475,1.7],
      [.435,1.8],[.33,1.85],[.19,1.89],[.135,1.97],[.13,2.08],[0,2.1]];
    const curve = new CatmullRomCurve3(points.map(([x,y]) => new Vector3(x,y,0)));
    return new LatheGeometry(curve.getPoints(100).map(p => new Vector2(Math.max(0,p.x), p.y)), 70);
  }, []);
  useEffect(() => () => { material.dispose(); core.dispose(); }, [core, material]);
  return <group ref={body} position={[0, -.84, 0]}>
    <mesh geometry={core} scale={[1,1,.62]} material={material}/>
    <mesh position={[0,2.186,.012]} scale={[.183,.231,.172]} material={material}><sphereGeometry args={[1,40,32]}/></mesh>
    <mesh position={[0,2.122,.124]} scale={[.132,.13,.096]} material={material}><sphereGeometry args={[1,28,24]}/></mesh>
    <mesh position={[0,2.17,.172]} scale={[.033,.055,.036]} material={material}><sphereGeometry args={[1,20,16]}/></mesh>
    {[-1, 1].map(d => <group key={d}>
      <mesh position={[d*.176,2.186,0]} scale={[.026,.056,.038]} material={material}><sphereGeometry args={[1,18,14]}/></mesh>
      <mesh position={[d*.44,1.723,0]} scale={[.155,.176,.148]} material={material}><sphereGeometry args={[1,32,27]}/></mesh>
      <mesh position={[d*.62,1.18,0]} scale={[.108,.105,.104]} material={material}><sphereGeometry args={[1,28,22]}/></mesh>
      <mesh position={[d*.71,.59,.035]} rotation={[0,0,d*.17]} scale={[.067,.126,.046]} material={material}><sphereGeometry args={[1,28,22]}/></mesh>
      <mesh position={[d*.25,.21,.025]} scale={[.13,.146,.128]} material={material}><sphereGeometry args={[1,30,24]}/></mesh>
      <mesh position={[d*.29,-.49,.071]} rotation={[0,d*.115,0]} scale={[.091,.085,.184]} material={material}><sphereGeometry args={[1,30,24]}/></mesh>
    </group>)}
    {VEINS.map((segment, index) => <Limb segment={segment} material={material} key={index}/>)}
  </group>;
}

export default function Human({angle, tilt, zoom, onFallback}: {angle: number; tilt: number; zoom: number; onFallback: () => void}) {
  return <Canvas orthographic camera={{position: [0,.2,6], zoom: 1, near: .1, far: 20}}
    style={{width: "100%", height: "100%"}} frameloop="demand" dpr={[1,1.5]}
    resize={{scroll: false}} fallback={<div className="fallback-message">三维资源暂不可用</div>}
    onCreated={({gl, camera, size}) => {
      const view = 3.64;
      const aspect = size.width / size.height;
      if ("left" in camera) {
        camera.left = -view * aspect / 2; camera.right = view * aspect / 2;
        camera.top = view / 2; camera.bottom = -view / 2; camera.updateProjectionMatrix();
      }
      gl.domElement.addEventListener("webglcontextlost", onFallback, {once: true});
    }}>
    <Projection />
    <ambientLight intensity={1.1}/>
    <directionalLight color="#d4fff0" position={[-3,3,4]} intensity={3.1}/>
    <directionalLight color="#83c3b0" position={[2,1,-3]} intensity={3.6}/>
    <directionalLight color="#e5dbbf" position={[4,-2,2]} intensity={0.8}/>
    <Body angle={angle} tilt={tilt} zoom={zoom}/>
  </Canvas>;
}

function Projection() {
  const {camera, size} = useThree();
  useEffect(() => {
    if ("left" in camera) {
      const aspect = size.width / size.height;
      camera.left = -1.82 * aspect; camera.right = 1.82 * aspect;
      camera.top = 1.82; camera.bottom = -1.82;
      camera.updateProjectionMatrix();
    }
  }, [camera, size]);
  return null;
}
