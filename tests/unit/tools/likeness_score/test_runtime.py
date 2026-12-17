"""Optional packages, interrupts and the stay on ComfyUI's device."""

import sys
from types import ModuleType, SimpleNamespace

import pytest
import torch

from kikotools.tools.likeness_score import runtime


class FakeLoadedModel:
    """ComfyUI's LoadedModel: knows its patcher and can unload it."""

    def __init__(self, patcher):
        self.model = patcher

    def model_unload(self):
        self.model.detach()


class FakePatcher:
    def __init__(self, model, load_device, offload_device):
        self.model = model
        self.load_device = load_device
        self.offload_device = offload_device

    def detach(self):
        self.model.to(self.offload_device)


@pytest.fixture
def comfy(monkeypatch):
    """Just enough of ComfyUI's memory management to see models come and go."""
    management = ModuleType("comfy.model_management")
    management.current_loaded_models = [FakeLoadedModel(SimpleNamespace())]
    management.get_torch_device = lambda: torch.device("cpu")
    management.cache_emptied = 0
    management.load_error = None

    def load_models_gpu(patchers):
        if management.load_error:
            raise management.load_error
        for patcher in patchers:
            management.current_loaded_models.insert(0, FakeLoadedModel(patcher))

    def soft_empty_cache():
        management.cache_emptied += 1

    management.load_models_gpu = load_models_gpu
    management.soft_empty_cache = soft_empty_cache
    patching = ModuleType("comfy.model_patcher")
    patching.ModelPatcher = FakePatcher
    package = ModuleType("comfy")
    package.model_management = management
    package.model_patcher = patching
    monkeypatch.setitem(sys.modules, "comfy", package)
    monkeypatch.setitem(sys.modules, "comfy.model_management", management)
    monkeypatch.setitem(sys.modules, "comfy.model_patcher", patching)
    return management


class Net(torch.nn.Linear):
    """Records every device it is sent to."""

    def __init__(self):
        super().__init__(1, 1)
        self.moves = []

    def to(self, device):
        self.moves.append(torch.device(device).type)
        return self


@pytest.mark.parametrize(
    "module, package",
    [("cv2", "opencv-python-headless"), ("transformers", "transformers")],
)
def test_a_missing_package_is_named_with_its_install_name(monkeypatch, module, package):
    monkeypatch.setitem(sys.modules, module, None)

    with pytest.raises(ImportError, match=f"'{module}'.*Install {package} "):
        runtime.require(module)


def test_interrupt_check_asks_comfyui(comfy):
    class Interrupted(BaseException):
        pass

    def throw():
        raise Interrupted

    comfy.throw_exception_if_processing_interrupted = throw

    with pytest.raises(Interrupted):
        runtime.check_interrupt()


def test_without_comfyui_the_network_runs_on_the_cpu():
    runtime.check_interrupt()
    with runtime.on_comfy_device(Net()) as device:
        assert device == torch.device("cpu")


def test_the_network_is_on_the_device_during_the_call_only(comfy):
    comfy.get_torch_device = lambda: torch.device("meta")
    others = list(comfy.current_loaded_models)
    net = Net()

    with runtime.on_comfy_device(net) as device:
        assert device == torch.device("meta")
        assert net.moves == ["meta"]
        assert len(comfy.current_loaded_models) == 2

    assert net.moves == ["meta", "cpu"]
    assert comfy.current_loaded_models == others
    assert comfy.cache_emptied == 1


def test_a_failing_call_leaves_nothing_on_the_device(comfy):
    comfy.get_torch_device = lambda: torch.device("meta")
    others = list(comfy.current_loaded_models)
    net = Net()

    with pytest.raises(RuntimeError, match="boom"):
        with runtime.on_comfy_device(net):
            raise RuntimeError("boom")

    assert net.moves[-1] == "cpu"
    assert comfy.current_loaded_models == others
    assert comfy.cache_emptied == 1


def test_a_failing_load_leaves_nothing_on_the_device(comfy):
    # ComfyUI only lists a model once it has loaded, so there is no entry to unload.
    comfy.load_error = MemoryError("full")
    net = Net()

    with pytest.raises(MemoryError):
        with runtime.on_comfy_device(net):
            pass

    assert net.moves == ["cpu"]
    assert len(comfy.current_loaded_models) == 1
    assert comfy.cache_emptied == 1
