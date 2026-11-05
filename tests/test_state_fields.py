import copy
import importlib
from pathlib import Path
import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch


_PACKAGE = "state_fields_test_domains"
_DOMAINS = Path(__file__).resolve().parents[1] / "bridge_extension" / "renderdoc_mcp_bridge" / "domains"
_package = types.ModuleType(_PACKAGE)
_package.__path__ = [str(_DOMAINS)]
_rd = types.SimpleNamespace(
    ShaderStage=SimpleNamespace(Vertex="vs", Hull="hs", Domain="ds", Geometry="gs", Pixel="ps", Compute="cs")
)
with patch.dict(sys.modules, {_PACKAGE: _package, "renderdoc": _rd}):
    PacketServiceMixin = importlib.import_module(_PACKAGE + ".packets").PacketServiceMixin
    ShaderServiceMixin = importlib.import_module(_PACKAGE + ".shader").ShaderServiceMixin
    BridgeService = importlib.import_module(_PACKAGE + ".base").BridgeService


class _Fields(SimpleNamespace):
    def __init__(self, **values):
        super().__init__(**values)
        self.fail = set()

    def __getattribute__(self, name):
        if name != "fail" and name in object.__getattribute__(self, "fail"):
            raise RuntimeError("unreadable " + name)
        return super().__getattribute__(name)


def _face(reference):
    return _Fields(
        function="CompareFunction.Equal", failOperation="StencilOperation.Keep",
        depthFailOperation="StencilOperation.Invert", passOperation="StencilOperation.Replace",
        reference=reference, compareMask=0x7F, writeMask=0x20,
    )


def _pipeline():
    equation = _Fields(source="BlendMultiplier.One", destination="BlendMultiplier.Zero", operation="BlendOperation.Add")
    blend = _Fields(
        enabled=False, logicOperationEnabled=False, logicOperation="LogicOperation.NoOp",
        colorBlend=equation, alphaBlend=equation, writeMask=15,
    )
    return _Fields(
        outputMerger=_Fields(
            depthStencilState=_Fields(
                depthEnable=True, depthFunction="CompareFunction.LessEqual", depthWrites=False,
                stencilEnable=True, frontFace=_face(39), backFace=_face(9),
            ),
            blendState=_Fields(alphaToCoverage=False, independentBlend=False, blends=[blend]),
            depthTarget=_Fields(
                resource="ResourceId::37", format=_Fields(Name=lambda: "D24_UNORM_S8_UINT"),
                firstMip=2, firstSlice=3,
            ),
        ),
        rasterizer=_Fields(
            state=_Fields(
                fillMode="FillMode.Solid", cullMode="CullMode.Back", frontCCW=False,
                depthBias=-4, depthBiasClamp=0.25, slopeScaledDepthBias=1.5, depthClip=True,
                scissorEnable=True, multisampleEnable=False, antialiasedLines=True,
                forcedSampleCount=4, conservativeRasterization="ConservativeRaster.Overestimate",
            ),
            viewports=[
                _Fields(x=-2.5, y=3.5, width=640.0, height=480.0, minDepth=0.2, maxDepth=0.9),
                _Fields(x=0.0, y=0.0, width=320.0, height=240.0, minDepth=0.0, maxDepth=1.0),
            ],
            scissors=[
                _Fields(x=-3, y=4, width=300, height=200, enabled=True),
                _Fields(x=0, y=0, width=0, height=0, enabled=False),
            ],
        ),
    )


class _Controller:
    def __init__(self, state):
        self.state = state
        self.calls = 0

    def SetFrameEvent(self, eid, force):
        self.event = (eid, force)

    def GetD3D11PipelineState(self):
        self.calls += 1
        if isinstance(self.state, Exception):
            raise self.state
        return self.state


class _Context:
    def __init__(self, state, api="D3D11", kind="Draw"):
        self.controller = _Controller(state)
        self.api = api
        self.action = _Fields(
            customName="DrawIndexedInstanced", kind=kind, numIndices=18, numInstances=2,
            vertexOffset=5, indexOffset=7, baseVertex=-3, instanceOffset=11,
        )

    def Replay(self):
        return SimpleNamespace(BlockInvoke=lambda fn: fn(self.controller))

    def APIProps(self):
        return SimpleNamespace(pipelineType="GraphicsAPI." + self.api)

    def IsCaptureLoaded(self):
        return True

    def GetAction(self, eid):
        return self.action


class _PacketService(PacketServiceMixin, BridgeService):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.warnings = []

    def _warn_swallow(self, context, exc):
        self.warnings.append((context, str(exc)))

    def _action_type(self, action):
        return action.kind

    def _pass_context_for_eid(self, eid):
        return {"marker_path": ""}

    def inspect_pipeline_state(self, params):
        return {"ok": True, "data": {"eid": params["eid"]}}

    def inspect_shader(self, params):
        return {"ok": True, "data": {"stage": params["stage"]}}

    def _event_io_packet(self, action, kind):
        return {}


class FixedFunctionStateTests(unittest.TestCase):
    def setUp(self):
        self.state = _pipeline()
        self.ctx = _Context(self.state)
        self.service = _PacketService(self.ctx)

    def snapshot(self):
        return self.service._fixed_function_state(10)

    def test_complete_d3d11_state(self):
        state = self.snapshot()
        self.assertFalse(state["limited_to_source_api"])
        self.assertEqual(state["depth"], {"enabled": True, "func": "LessEqual", "write": False})
        self.assertFalse(state["blend"]["targets"][0]["enabled"])
        self.assertEqual(state["stencil"], {
            "enabled": True,
            "front": {"func": "Equal", "fail": "Keep", "depth_fail": "Invert", "pass": "Replace",
                      "ref": 39, "read_mask": 127, "write_mask": 32},
            "back": {"func": "Equal", "fail": "Keep", "depth_fail": "Invert", "pass": "Replace",
                     "ref": 9, "read_mask": 127, "write_mask": 32},
        })
        self.assertEqual(state["rast"], {
            "fill": "Solid", "cull": "Back", "front_ccw": False,
            "depth_bias": -4, "depth_bias_clamp": 0.25, "slope_scaled_depth_bias": 1.5,
            "depth_clip": True, "scissor_enabled": True, "multisample": False,
            "antialiased_lines": True, "forced_sample_count": 4,
            "conservative_rasterization": "Overestimate",
        })
        self.assertEqual(state["viewports"], [
            {"x": -2.5, "y": 3.5, "width": 640.0, "height": 480.0, "min_depth": 0.2, "max_depth": 0.9},
            {"x": 0.0, "y": 0.0, "width": 320.0, "height": 240.0, "min_depth": 0.0, "max_depth": 1.0},
        ])
        self.assertEqual(state["scissors"], [
            {"x": -3, "y": 4, "width": 300, "height": 200, "enabled": True},
            {"x": 0, "y": 0, "width": 0, "height": 0, "enabled": False},
        ])
        self.assertEqual(state["dsv"], {"rid": "ResourceId::37", "fmt": "D24_UNORM_S8_UINT", "mip": 2, "slice": 3})
        self.assertEqual(self.ctx.controller.event, (10, True))
        self.assertEqual(self.service.warnings, [])

    def assert_field_failure(self, obj, attribute, path):
        expected = copy.deepcopy(self.snapshot())
        target = expected
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = None
        self.service.warnings.clear()
        obj.fail.add(attribute)
        try:
            self.assertEqual(self.snapshot(), expected)
            self.assertEqual(len(self.service.warnings), 1)
            self.assertTrue(self.service.warnings[0][0].endswith(attribute))
        finally:
            obj.fail.remove(attribute)

    def test_each_stencil_field_failure_is_isolated(self):
        ds = self.state.outputMerger.depthStencilState
        self.assert_field_failure(ds, "stencilEnable", ["stencil", "enabled"])
        for side, face in [("front", ds.frontFace), ("back", ds.backFace)]:
            for attr, key in [
                ("function", "func"), ("failOperation", "fail"), ("depthFailOperation", "depth_fail"),
                ("passOperation", "pass"), ("reference", "ref"), ("compareMask", "read_mask"),
                ("writeMask", "write_mask"),
            ]:
                with self.subTest(side=side, attribute=attr):
                    self.assert_field_failure(face, attr, ["stencil", side, key])

    def test_each_rasterizer_field_failure_is_isolated(self):
        for attr, key in [
            ("fillMode", "fill"), ("cullMode", "cull"), ("frontCCW", "front_ccw"),
            ("depthBias", "depth_bias"), ("depthBiasClamp", "depth_bias_clamp"),
            ("slopeScaledDepthBias", "slope_scaled_depth_bias"), ("depthClip", "depth_clip"),
            ("scissorEnable", "scissor_enabled"), ("multisampleEnable", "multisample"),
            ("antialiasedLines", "antialiased_lines"), ("forcedSampleCount", "forced_sample_count"),
            ("conservativeRasterization", "conservative_rasterization"),
        ]:
            with self.subTest(attribute=attr):
                self.assert_field_failure(self.state.rasterizer.state, attr, ["rast", key])

    def test_each_viewport_field_failure_keeps_other_viewports(self):
        for i, viewport in enumerate(self.state.rasterizer.viewports):
            for attr, key in [("x", "x"), ("y", "y"), ("width", "width"), ("height", "height"),
                              ("minDepth", "min_depth"), ("maxDepth", "max_depth")]:
                with self.subTest(index=i, attribute=attr):
                    self.assert_field_failure(viewport, attr, ["viewports", i, key])

    def test_each_scissor_field_failure_keeps_other_scissors(self):
        for i, scissor in enumerate(self.state.rasterizer.scissors):
            for attr in ["x", "y", "width", "height", "enabled"]:
                with self.subTest(index=i, attribute=attr):
                    self.assert_field_failure(scissor, attr, ["scissors", i, attr])

    def test_each_dsv_field_failure_is_isolated(self):
        for attr, key in [("resource", "rid"), ("format", "fmt"), ("firstMip", "mip"), ("firstSlice", "slice")]:
            with self.subTest(attribute=attr):
                self.assert_field_failure(self.state.outputMerger.depthTarget, attr, ["dsv", key])
        self.state.outputMerger.depthTarget.format.fail.add("Name")
        result = self.snapshot()["dsv"]
        self.assertIsNone(result["fmt"])
        self.assertEqual(result["rid"], "ResourceId::37")

    def test_missing_or_none_fields_are_not_false_or_zero(self):
        del self.state.outputMerger.depthStencilState.frontFace.reference
        self.state.outputMerger.depthStencilState.stencilEnable = None
        self.state.rasterizer.state.multisampleEnable = None
        self.state.rasterizer.state.forcedSampleCount = None
        result = self.snapshot()
        self.assertIsNone(result["stencil"]["enabled"])
        self.assertIsNone(result["stencil"]["front"]["ref"])
        self.assertIsNone(result["rast"]["multisample"])
        self.assertIsNone(result["rast"]["forced_sample_count"])
        self.assertEqual(len(self.service.warnings), 4)

    def test_empty_bindings_differ_from_failed_collection(self):
        self.state.rasterizer.viewports = []
        self.state.rasterizer.scissors = []
        self.assertEqual(self.snapshot()["viewports"], [])
        self.assertEqual(self.snapshot()["scissors"], [])
        self.state.rasterizer.fail.add("viewports")
        result = self.snapshot()
        self.assertIsNone(result["viewports"])
        self.assertEqual(result["scissors"], [])
        self.assertTrue(self.service.warnings[-1][0].endswith("viewports"))

    def test_failed_front_face_does_not_drop_back_face(self):
        self.assert_field_failure(self.state.outputMerger.depthStencilState, "frontFace", ["stencil", "front"])

    def test_non_d3d11_is_still_limited(self):
        for api in ["Vulkan", "OpenGL", "D3D12"]:
            with self.subTest(api=api):
                self.ctx.api = api
                state = self.snapshot()
                self.assertTrue(state["limited_to_source_api"])
                for key in ["blend", "depth", "rast", "stencil", "viewports", "scissors", "dsv"]:
                    self.assertIsNone(state[key])
        self.assertEqual(self.ctx.controller.calls, 0)

    def test_failed_pipeline_query_does_not_fail_packet(self):
        self.ctx.controller.state = RuntimeError("pipeline unavailable")
        result = self.service.get_draw_packet({"eid": 10})
        self.assertTrue(result["ok"])
        self.assertTrue(result["data"]["state"]["limited_to_source_api"])
        self.assertIsNone(result["data"]["state"]["stencil"])
        self.assertEqual(result["data"]["counts"]["base_vertex"], -3)

    def test_draw_offsets_preserve_negative_base_vertex_and_zero(self):
        result = self.service.get_draw_packet({"eid": 10})
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["counts"], {
            "idx": 18, "inst": 2, "start_vertex": 5, "start_index": 7,
            "base_vertex": -3, "start_instance": 11,
        })
        self.ctx.action.vertexOffset = 0
        self.ctx.action.instanceOffset = 0
        result = self.service.get_draw_packet({"eid": 10})
        self.assertEqual(result["data"]["counts"]["start_vertex"], 0)
        self.assertEqual(result["data"]["counts"]["start_instance"], 0)

    def test_each_draw_offset_failure_is_isolated(self):
        normal = self.service.get_draw_packet({"eid": 10})["data"]["counts"]
        for attr, key in [("vertexOffset", "start_vertex"), ("indexOffset", "start_index"),
                          ("baseVertex", "base_vertex"), ("instanceOffset", "start_instance")]:
            with self.subTest(attribute=attr):
                self.ctx.action.fail.add(attr)
                self.service.warnings.clear()
                result = self.service.get_draw_packet({"eid": 10})
                self.assertTrue(result["ok"])
                self.assertEqual(result["data"]["counts"], dict(normal, **{key: None}))
                self.assertEqual(len(self.service.warnings), 1)
                self.ctx.action.fail.remove(attr)

    def test_non_draw_and_non_d3d11_counts_unchanged(self):
        self.ctx.action.kind = "Dispatch"
        self.assertEqual(self.service.get_draw_packet({"eid": 10})["data"]["counts"], {"idx": 18, "inst": 2})
        self.ctx.action.kind = "Draw"
        self.ctx.api = "Vulkan"
        self.assertEqual(self.service.get_draw_packet({"eid": 10})["data"]["counts"], {"idx": 18, "inst": 2})


def _sampler(index):
    return _Fields(
        access=_Fields(index=index),
        sampler=_Fields(
            filter=_Fields(minify="FilterMode.Linear", magnify="FilterMode.Point",
                           mip="FilterMode.Linear", filter="FilterFunction.Comparison"),
            addressU="AddressMode.ClampEdge", addressV="AddressMode.Wrap", addressW="AddressMode.ClampBorder",
            compareFunction="CompareFunction.LessEqual", maxAnisotropy=16.0,
            minLOD=0.0, maxLOD=8.0, mipBias=-0.5,
            borderColorValue=_Fields(floatValue=(0.1, 0.2, 0.3, 1.0)),
        ),
    )


class _SamplerPipe:
    def __init__(self, samplers):
        self.samplers = samplers
        self.d3d11 = True

    def IsCaptureD3D11(self):
        return self.d3d11

    def GetReadOnlyResources(self, stage, only_used):
        return []

    def GetReadWriteResources(self, stage, only_used):
        return []

    def GetConstantBlocks(self, stage, only_used):
        return []

    def GetSamplers(self, stage, only_used):
        return self.samplers


class _ShaderService(ShaderServiceMixin, BridgeService):
    def __init__(self):
        super().__init__(None)
        self.warnings = []

    def _warn_swallow(self, context, exc):
        self.warnings.append((context, str(exc)))


class SamplerStateTests(unittest.TestCase):
    def setUp(self):
        self.service = _ShaderService()
        self.samplers = [_sampler(0), _sampler(1)]
        self.pipe = _SamplerPipe(self.samplers)
        self.reflection = SimpleNamespace(samplers=[
            SimpleNamespace(fixedBindNumber=0, name="sampler0"),
            SimpleNamespace(fixedBindNumber=1, name="sampler1"),
        ])

    def bindings(self):
        return self.service._collect_shader_bindings(self.pipe, "ps", self.reflection)

    def test_used_descriptor_sampler_fields(self):
        result = self.bindings()
        self.assertEqual(result["srv"], [])
        self.assertEqual(result["smp"][0], {
            "slot": 0, "name": "sampler0",
            "filter": {"minify": "Linear", "magnify": "Point", "mip": "Linear", "func": "Comparison"},
            "address_u": "ClampEdge", "address_v": "Wrap", "address_w": "ClampBorder",
            "compare_func": "LessEqual", "max_anisotropy": 16.0,
            "min_lod": 0.0, "max_lod": 8.0, "mip_lod_bias": -0.5,
            "border_color": [0.1, 0.2, 0.3, 1.0],
        })
        self.assertEqual(result["smp"][1]["slot"], 1)
        self.assertEqual(result["smp"][1]["name"], "sampler1")
        self.assertEqual(self.service.warnings, [])

    def test_each_sampler_field_failure_keeps_other_sampler(self):
        normal = self.bindings()
        for attr, key in [
            ("addressU", "address_u"), ("addressV", "address_v"), ("addressW", "address_w"),
            ("compareFunction", "compare_func"), ("maxAnisotropy", "max_anisotropy"),
            ("minLOD", "min_lod"), ("maxLOD", "max_lod"), ("mipBias", "mip_lod_bias"),
            ("borderColorValue", "border_color"),
        ]:
            with self.subTest(attribute=attr):
                self.samplers[0].sampler.fail.add(attr)
                self.service.warnings.clear()
                expected = copy.deepcopy(normal)
                expected["smp"][0][key] = None
                self.assertEqual(self.bindings(), expected)
                self.assertEqual(len(self.service.warnings), 1)
                self.assertTrue(self.service.warnings[0][0].endswith(attr))
                self.samplers[0].sampler.fail.remove(attr)

    def test_each_filter_field_failure_is_isolated(self):
        normal = self.bindings()
        for attr, key in [("minify", "minify"), ("magnify", "magnify"), ("mip", "mip"), ("filter", "func")]:
            with self.subTest(attribute=attr):
                self.samplers[0].sampler.filter.fail.add(attr)
                self.service.warnings.clear()
                expected = copy.deepcopy(normal)
                expected["smp"][0]["filter"][key] = None
                self.assertEqual(self.bindings(), expected)
                self.assertEqual(len(self.service.warnings), 1)
                self.samplers[0].sampler.filter.fail.remove(attr)

    def test_missing_sampler_and_filter_parent_are_null(self):
        self.samplers[0].fail.add("sampler")
        result = self.bindings()["smp"]
        self.assertEqual(result[0]["name"], "sampler0")
        self.assertTrue(all(value is None for key, value in result[0].items() if key not in ["slot", "name"]))
        self.assertEqual(result[1]["address_u"], "ClampEdge")
        self.samplers[0].fail.clear()
        self.samplers[0].sampler.fail.add("filter")
        self.assertIsNone(self.bindings()["smp"][0]["filter"])
        self.assertEqual(self.bindings()["smp"][0]["address_u"], "ClampEdge")

    def test_border_components_failure_and_none_scalar_are_null(self):
        self.samplers[0].sampler.borderColorValue.fail.add("floatValue")
        self.samplers[0].sampler.maxAnisotropy = None
        result = self.bindings()["smp"][0]
        self.assertIsNone(result["border_color"])
        self.assertIsNone(result["max_anisotropy"])
        self.assertEqual(result["min_lod"], 0.0)
        self.assertEqual(len(self.service.warnings), 2)

    def test_filter_function_modes_are_not_reduced_to_boolean(self):
        for mode in ["Normal", "Comparison", "Minimum", "Maximum"]:
            with self.subTest(mode=mode):
                self.samplers[0].sampler.filter.filter = "FilterFunction." + mode
                self.assertEqual(self.bindings()["smp"][0]["filter"]["func"], mode)

    def test_non_d3d11_sampler_shape_unchanged(self):
        self.pipe.d3d11 = False
        self.samplers[0].fail.add("sampler")
        self.assertEqual(self.bindings()["smp"], [{"slot": 0, "name": "sampler0"}, {"slot": 1, "name": "sampler1"}])
        self.assertEqual(self.service.warnings, [])


class StateFieldTransportTests(unittest.TestCase):
    def test_runtime_returns_new_fields_without_trimming(self):
        from renderdoc_mcp.server.runtime import LiveToolRegistry

        packet = _PacketService(_Context(_pipeline())).get_draw_packet({"eid": 10})
        shader_service = _ShaderService()
        bindings = shader_service._collect_shader_bindings(_SamplerPipe([_sampler(0)]), "ps", SimpleNamespace())
        shader = {"ok": True, "data": {"bindings": bindings}}
        replies = {"get_draw_packet": packet, "inspect_shader": shader}

        class Client:
            def call(self, method, params, window_id=None):
                return replies[method]

        registry = LiveToolRegistry(client=Client())
        self.assertIs(registry.invoke("get_draw_packet", {"eid": 10}), packet)
        self.assertIs(registry.invoke("inspect_shader", {"eid": 10, "stage": "ps"}), shader)

    def test_hint_enrichment_preserves_state_and_counts(self):
        from renderdoc_mcp.capture_hints import attach_capture_hints

        packet = _PacketService(_Context(_pipeline())).get_draw_packet({"eid": 10})
        with patch("renderdoc_mcp.capture_hints.load_capture_hints", return_value={"ok": True, "data": {"hints": {}}}):
            enriched = attach_capture_hints(packet, "example.rdc", packet_kind="draw")
        self.assertEqual(enriched["data"]["state"], packet["data"]["state"])
        self.assertEqual(enriched["data"]["counts"], packet["data"]["counts"])


if __name__ == "__main__":
    unittest.main()
