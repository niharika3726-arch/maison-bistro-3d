(function () {
  /**
   * Lightweight Three.js hero sunbeam/dust particle layer.
   * Respects prefers-reduced-motion and pauses rendering when the tab is hidden.
   */
  class Hero3DScene {
    constructor(canvasId) {
      this.canvas = document.getElementById(canvasId);
      this.reducedMotion =
        typeof window.matchMedia === "function" &&
        window.matchMedia("(prefers-reduced-motion: reduce)").matches;

      if (!this.canvas || typeof THREE === "undefined" || this.reducedMotion) return;

      try {
        this.scene = new THREE.Scene();
        const width = this.canvas.clientWidth || 560;
        const height = this.canvas.clientHeight || 460;

        this.camera = new THREE.PerspectiveCamera(42, width / height, 0.1, 100);
        this.camera.position.set(0, 0, 4.5);

        this.renderer = new THREE.WebGLRenderer({
          canvas: this.canvas,
          alpha: true,
          antialias: true,
          powerPreference: "low-power",
        });
        this.renderer.setSize(width, height);
        this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));

        const pCount = 50;
        const pGeo = new THREE.BufferGeometry();
        const positions = new Float32Array(pCount * 3);
        for (let i = 0; i < pCount; i++) {
          positions[i * 3] = (Math.random() - 0.5) * 6;
          positions[i * 3 + 1] = (Math.random() - 0.5) * 4;
          positions[i * 3 + 2] = (Math.random() - 0.5) * 2;
        }
        pGeo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
        this.particleMat = new THREE.PointsMaterial({
          color: 0xffd78a,
          size: 0.055,
          transparent: true,
          opacity: 0.72,
        });
        this.particles = new THREE.Points(pGeo, this.particleMat);
        this.scene.add(this.particles);

        this.clock = new THREE.Clock();
        this._rafId = null;
        window.addEventListener("resize", () => this.onResize());
        document.addEventListener("visibilitychange", () => {
          if (document.hidden && this._rafId) {
            cancelAnimationFrame(this._rafId);
            this._rafId = null;
          } else if (!document.hidden && !this._rafId) {
            this.animate();
          }
        });
        this.animate();
      } catch (err) {
        console.warn("Hero3D particle fallback:", err);
      }
    }

    setSunsetProgress(t) {
      if (!this.particleMat || typeof THREE === "undefined") return;
      const morning = new THREE.Color(0xffe7ad);
      const sunset = new THREE.Color(0xff8e47);
      this.particleMat.color.copy(morning.lerp(sunset, t));
    }

    onResize() {
      if (!this.canvas || !this.renderer) return;
      const parent = this.canvas.parentElement;
      const w = (parent && parent.clientWidth) || 560;
      const h = (parent && parent.clientHeight) || 460;
      this.camera.aspect = w / h;
      this.camera.updateProjectionMatrix();
      this.renderer.setSize(w, h);
    }

    animate() {
      if (!this.renderer || document.hidden) return;
      this._rafId = requestAnimationFrame(() => this.animate());
      const elapsed = this.clock.getElapsedTime();
      if (this.particles) {
        this.particles.rotation.y = elapsed * 0.04;
        this.particles.position.y = Math.sin(elapsed * 0.6) * 0.08;
      }
      this.renderer.render(this.scene, this.camera);
    }
  }

  window.Maison3D = { Hero3DScene };
})();
