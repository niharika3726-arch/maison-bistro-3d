(function () {
  function makeOakTexture() {
    const c = document.createElement("canvas");
    c.width = 512;
    c.height = 512;
    const ctx = c.getContext("2d");

    ctx.fillStyle = "#a5764c";
    ctx.fillRect(0, 0, 512, 512);

    for (let i = 0; i < 140; i++) {
      const y = (i / 140) * 512;
      ctx.strokeStyle = i % 3 === 0 ? "rgba(74, 46, 24, 0.14)" : "rgba(225, 185, 138, 0.1)";
      ctx.lineWidth = 1 + (i % 4);
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.bezierCurveTo(170, y + Math.sin(i) * 6, 340, y - Math.cos(i) * 6, 512, y);
      ctx.stroke();
    }

    for (let p = 1; p < 4; p++) {
      ctx.fillStyle = "rgba(58, 34, 18, 0.22)";
      ctx.fillRect(0, p * 128, 512, 2);
    }

    const tex = new THREE.CanvasTexture(c);
    tex.wrapS = THREE.RepeatWrapping;
    tex.wrapT = THREE.RepeatWrapping;
    return tex;
  }

  function makeDishTexture(modelType, accentHex) {
    const c = document.createElement("canvas");
    c.width = 256;
    c.height = 256;
    const ctx = c.getContext("2d");

    ctx.fillStyle = "#f5efe3";
    ctx.fillRect(0, 0, 256, 256);

    if (modelType === "espresso_cup") {
      ctx.fillStyle = "#7a4622";
      ctx.beginPath();
      ctx.arc(128, 128, 112, 0, Math.PI * 2);
      ctx.fill();
      // Latte rosette
      ctx.fillStyle = "#f6ead6";
      for (let i = 0; i < 5; i++) {
        ctx.beginPath();
        ctx.ellipse(128, 78 + i * 24, 34 - i * 4, 12, 0, 0, Math.PI * 2);
        ctx.fill();
      }
    } else if (modelType === "chocolate_tart" || modelType === "berry_tart") {
      ctx.fillStyle = "#4a241b";
      ctx.beginPath();
      ctx.arc(128, 128, 108, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#2d130e";
      ctx.beginPath();
      ctx.arc(128, 128, 92, 0, Math.PI * 2);
      ctx.fill();
      // Raspberries & gold leaf
      const berries = [[105, 108], [148, 112], [126, 146], [128, 96]];
      berries.forEach(([x, y]) => {
        ctx.fillStyle = "#b8283b";
        ctx.beginPath();
        ctx.arc(x, y, 16, 0, Math.PI * 2);
        ctx.fill();
      });
      ctx.fillStyle = "#e3b55a";
      ctx.fillRect(142, 136, 12, 10);
    } else if (modelType === "pasta_bowl") {
      ctx.fillStyle = "#e7d8be";
      ctx.beginPath();
      ctx.arc(128, 128, 108, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = "#d9a74e";
      ctx.lineWidth = 10;
      for (let r = 20; r <= 78; r += 16) {
        ctx.beginPath();
        ctx.arc(128, 128, r, 0.2 * r, 0.2 * r + Math.PI * 1.45);
        ctx.stroke();
      }
      // Cherry tomatoes & basil
      [[88, 102], [166, 134], [116, 166]].forEach(([x, y]) => {
        ctx.fillStyle = "#c93b2b";
        ctx.beginPath();
        ctx.arc(x, y, 13, 0, Math.PI * 2);
        ctx.fill();
      });
      ctx.fillStyle = "#3c6e35";
      ctx.beginPath();
      ctx.ellipse(134, 118, 18, 9, 0.5, 0, Math.PI * 2);
      ctx.fill();
    } else if (modelType === "croissant_plate" || modelType === "sourdough_board") {
      ctx.fillStyle = "#c88a42";
      ctx.beginPath();
      ctx.ellipse(128, 128, 92, 62, -0.25, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = "#8a531e";
      ctx.lineWidth = 6;
      for (let x = 76; x <= 178; x += 26) {
        ctx.beginPath();
        ctx.moveTo(x, 86);
        ctx.lineTo(x + 14, 168);
        ctx.stroke();
      }
      ctx.fillStyle = "rgba(255, 246, 224, 0.65)";
      ctx.beginPath();
      ctx.arc(128, 128, 18, 0, Math.PI * 2);
      ctx.fill();
    } else {
      ctx.fillStyle = accentHex || "#7a9a7e";
      ctx.beginPath();
      ctx.arc(128, 128, 86, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#3d6b39";
      ctx.beginPath();
      ctx.ellipse(115, 118, 28, 14, 0.4, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#f2e7d5";
      ctx.beginPath();
      ctx.arc(146, 138, 22, 0, Math.PI * 2);
      ctx.fill();
    }

    return new THREE.CanvasTexture(c);
  }

  function createFoodMesh(modelType, accentHex) {
    const group = new THREE.Group();
    const plateMat = new THREE.MeshStandardMaterial({
      color: 0xf7f1e6,
      roughness: 0.25,
      metalness: 0.05,
    });

    const plate = new THREE.Mesh(
      new THREE.CylinderGeometry(0.64, 0.5, 0.07, 36),
      plateMat
    );
    plate.castShadow = true;
    plate.receiveShadow = true;
    group.add(plate);

    const dishTex = makeDishTexture(modelType, accentHex);

    if (modelType === "espresso_cup") {
      const cup = new THREE.Mesh(
        new THREE.CylinderGeometry(0.3, 0.22, 0.34, 32),
        plateMat
      );
      cup.position.y = 0.2;
      cup.castShadow = true;
      group.add(cup);

      const crema = new THREE.Mesh(
        new THREE.CircleGeometry(0.28, 32),
        new THREE.MeshStandardMaterial({ map: dishTex, roughness: 0.35 })
      );
      crema.rotation.x = -Math.PI / 2;
      crema.position.y = 0.375;
      group.add(crema);
    } else {
      const foodTop = new THREE.Mesh(
        new THREE.CylinderGeometry(0.46, 0.44, 0.09, 32),
        [
          new THREE.MeshStandardMaterial({ color: accentHex || "#c8964e", roughness: 0.55 }),
          new THREE.MeshStandardMaterial({ map: dishTex, roughness: 0.45 }),
          plateMat,
        ]
      );
      foodTop.position.y = 0.08;
      foodTop.castShadow = true;
      group.add(foodTop);
    }

    return group;
  }

  class Hero3DScene {
    constructor(canvasId) {
      this.canvas = document.getElementById(canvasId);
      if (!this.canvas || typeof THREE === "undefined") return;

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
        });
        this.renderer.setSize(width, height);
        this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));

        // Subtle golden sunbeams / dust particles floating over the photorealistic hero dish photo
        const pCount = 55;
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
        window.addEventListener("resize", () => this.onResize());
        this.animate();
      } catch (err) {
        console.warn("Hero3D particle fallback:", err);
      }
    }

    setSunsetProgress(t) {
      if (!this.particleMat) return;
      const morning = new THREE.Color(0xffe7ad);
      const sunset = new THREE.Color(0xff8e47);
      this.particleMat.color.copy(morning.lerp(sunset, t));
    }

    onResize() {
      if (!this.canvas || !this.renderer) return;
      const parent = this.canvas.parentElement;
      const w = parent.clientWidth || 560;
      const h = parent.clientHeight || 460;
      this.camera.aspect = w / h;
      this.camera.updateProjectionMatrix();
      this.renderer.setSize(w, h);
    }

    animate() {
      if (!this.renderer) return;
      requestAnimationFrame(() => this.animate());
      const elapsed = this.clock.getElapsedTime();
      if (this.particles) {
        this.particles.rotation.y = elapsed * 0.04;
        this.particles.position.y = Math.sin(elapsed * 0.6) * 0.08;
      }
      this.renderer.render(this.scene, this.camera);
    }
  }

  class Table3DScene {
    constructor(canvasId, overlayId) {
      this.canvas = document.getElementById(canvasId);
      this.overlay = document.getElementById(overlayId);
      this.plates = [];
      this.orbitAngle = 0.45;
      this.orbitPitch = 0.74;
      this.isDragging = false;
      this.lastX = 0;
      this.lastY = 0;
      this.webglReady = false;

      if (!this.canvas || typeof THREE === "undefined") return;

      try {
        this.scene = new THREE.Scene();
        const w = this.canvas.clientWidth || 720;
        const h = this.canvas.clientHeight || 520;

        this.camera = new THREE.PerspectiveCamera(42, w / h, 0.1, 100);
        this.renderer = new THREE.WebGLRenderer({
          canvas: this.canvas,
          alpha: true,
          antialias: true,
        });
        this.renderer.setSize(w, h);
        this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
        this.renderer.shadowMap.enabled = true;

        const ambient = new THREE.AmbientLight(0xfff1dc, 0.9);
        this.scene.add(ambient);

        const sun = new THREE.DirectionalLight(0xffe1b5, 1.45);
        sun.position.set(3.5, 6, 3.5);
        sun.castShadow = true;
        this.scene.add(sun);

        const oakMat = new THREE.MeshStandardMaterial({
          map: makeOakTexture(),
          roughness: 0.52,
          metalness: 0.05,
        });
        const tableTop = new THREE.Mesh(
          new THREE.CylinderGeometry(2.65, 2.58, 0.18, 48),
          oakMat
        );
        tableTop.position.y = -0.1;
        tableTop.receiveShadow = true;
        this.scene.add(tableTop);

        const pedestal = new THREE.Mesh(
          new THREE.CylinderGeometry(0.28, 0.36, 1.8, 24),
          new THREE.MeshStandardMaterial({ color: 0x3b281c, roughness: 0.5 })
        );
        pedestal.position.y = -1.05;
        this.scene.add(pedestal);

        this.itemsGroup = new THREE.Group();
        this.scene.add(this.itemsGroup);

        this.bindDrag();
        window.addEventListener("resize", () => this.onResize());
        this.updateCamera();
        this.webglReady = true;
        this.animate();
      } catch (err) {
        console.warn("Table3D fallback:", err);
      }
    }

    bindDrag() {
      this.canvas.addEventListener("pointerdown", (e) => {
        this.isDragging = true;
        this.lastX = e.clientX;
        this.lastY = e.clientY;
      });
      window.addEventListener("pointermove", (e) => {
        if (!this.isDragging) return;
        const dx = e.clientX - this.lastX;
        const dy = e.clientY - this.lastY;
        this.lastX = e.clientX;
        this.lastY = e.clientY;
        this.orbitAngle -= dx * 0.008;
        this.orbitPitch = Math.max(0.35, Math.min(1.15, this.orbitPitch + dy * 0.006));
        this.updateCamera();
      });
      window.addEventListener("pointerup", () => {
        this.isDragging = false;
      });
    }

    updateCamera() {
      if (!this.camera) return;
      const radius = 5.4;
      const x = Math.sin(this.orbitAngle) * Math.cos(this.orbitPitch) * radius;
      const y = Math.sin(this.orbitPitch) * radius + 0.5;
      const z = Math.cos(this.orbitAngle) * Math.cos(this.orbitPitch) * radius;
      this.camera.position.set(x, y, z);
      this.camera.lookAt(0, 0.1, 0);
    }

    syncCartItems(items) {
      this.plates = [];

      if (this.webglReady && this.itemsGroup) {
        while (this.itemsGroup.children.length > 0) {
          this.itemsGroup.remove(this.itemsGroup.children[0]);
        }
        const count = items.length;
        items.forEach((item, idx) => {
          const mesh = createFoodMesh(item.model_type, item.accent_hex);
          const angle = (idx / Math.max(1, count)) * Math.PI * 2 + 0.4;
          const dist = count === 1 ? 0 : Math.min(1.45, 0.95 + count * 0.08);
          mesh.position.set(Math.cos(angle) * dist, 0.02, Math.sin(angle) * dist);
          this.itemsGroup.add(mesh);

          this.plates.push({
            cartItemId: item.cart_item_id,
            name: item.name,
            quantity: item.quantity,
            price: item.price,
            mesh,
          });
        });
      } else {
        items.forEach((item, idx) => {
          this.plates.push({
            cartItemId: item.cart_item_id,
            name: item.name,
            quantity: item.quantity,
            price: item.price,
            mesh: null,
            fallbackIdx: idx,
          });
        });
      }

      this.renderFloatingPills();
    }

    renderFloatingPills() {
      if (!this.overlay) return;
      this.overlay.innerHTML = "";
      this.plates.forEach((plate, idx) => {
        const pill = document.createElement("div");
        pill.className = "table-dish-pill";
        pill.dataset.cartItemId = String(plate.cartItemId);
        pill.innerHTML = `
          <button type="button" class="stepper-btn" data-action="dec" aria-label="Decrease">&minus;</button>
          <span>${plate.quantity}&times; ${plate.name}</span>
          <button type="button" class="stepper-btn" data-action="inc" aria-label="Increase">+</button>
        `;
        if (!this.webglReady) {
          const cols = Math.min(3, Math.max(1, this.plates.length));
          const col = idx % cols;
          const row = Math.floor(idx / cols);
          pill.style.left = `${((col + 1) / (cols + 1)) * 100}%`;
          pill.style.top = `${36 + row * 24}%`;
        }
        plate.pillEl = pill;
        this.overlay.appendChild(pill);
      });
    }

    updatePillPositions() {
      if (!this.webglReady || !this.canvas || !this.plates.length) return;
      const w = this.canvas.clientWidth;
      const h = this.canvas.clientHeight;
      if (!w || !h) return;
      const vec = new THREE.Vector3();

      this.plates.forEach((plate) => {
        if (!plate.pillEl || !plate.mesh) return;
        plate.mesh.getWorldPosition(vec);
        vec.y += 0.55;
        vec.project(this.camera);
        const x = (vec.x * 0.5 + 0.5) * w;
        const y = (-vec.y * 0.5 + 0.5) * h;
        plate.pillEl.style.left = `${x}px`;
        plate.pillEl.style.top = `${y}px`;
      });
    }

    onResize() {
      if (!this.webglReady || !this.canvas || !this.renderer) return;
      const parent = this.canvas.parentElement;
      const w = parent.clientWidth || 720;
      const h = parent.clientHeight || 520;
      this.camera.aspect = w / h;
      this.camera.updateProjectionMatrix();
      this.renderer.setSize(w, h);
    }

    animate() {
      if (!this.webglReady || !this.renderer) return;
      requestAnimationFrame(() => this.animate());
      if (!this.isDragging && this.itemsGroup) {
        this.orbitAngle += 0.0012;
        this.updateCamera();
      }
      this.renderer.render(this.scene, this.camera);
      this.updatePillPositions();
    }
  }

  window.Maison3D = { Hero3DScene, Table3DScene };
})();
