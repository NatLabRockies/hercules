import copy

from hercules.plant_components.electrolyzer_plant import ElectrolyzerPlant

from tests.test_inputs.h_dict import h_dict_electrolyzer


def test_interconnect_limit_import():
    # Calls step() directly, so power_setpoint uses the internal sign (consumption positive)
    # Test with no grid import
    test_h_dict = copy.deepcopy(h_dict_electrolyzer)
    electrolyzer = ElectrolyzerPlant(test_h_dict, "electrolyzer")

    step_inputs = {
        "plant": {
            "locally_generated_power": 3000,
            "interconnect_limit_import": 0.0,
        },
        "electrolyzer": {
            "power_setpoint": 2000,
        },
    }

    for _ in range(100):  # Run 100 steps
        out = electrolyzer.step(step_inputs)
    H2_output_2000 = out["electrolyzer"]["H2_output"]

    # Match locally available power
    test_h_dict = copy.deepcopy(h_dict_electrolyzer)
    electrolyzer = ElectrolyzerPlant(test_h_dict, "electrolyzer")
    step_inputs["electrolyzer"]["power_setpoint"] = 3000
    for _ in range(100):  # Run 100 steps
        out = electrolyzer.step(step_inputs)
    H2_output_3000 = out["electrolyzer"]["H2_output"]

    assert H2_output_3000 > H2_output_2000

    # Ask exceeds locally available power
    test_h_dict = copy.deepcopy(h_dict_electrolyzer)
    electrolyzer = ElectrolyzerPlant(test_h_dict, "electrolyzer")
    step_inputs["electrolyzer"]["power_setpoint"] = 4000
    for _ in range(100):  # Run 100 steps
        out = electrolyzer.step(step_inputs)
    H2_output_4000 = out["electrolyzer"]["H2_output"]
    assert H2_output_4000 == H2_output_3000

    # Now, allow grid import and repeat tests
    step_inputs["plant"]["interconnect_limit_import"] = 2000.0
    step_inputs["electrolyzer"]["power_setpoint"] = 6000.0
    out = electrolyzer.step(step_inputs)
    assert out["electrolyzer"]["power_allocated"] == 5000.0

    test_h_dict = copy.deepcopy(h_dict_electrolyzer)
    electrolyzer = ElectrolyzerPlant(test_h_dict, "electrolyzer")

    step_inputs["electrolyzer"]["power_setpoint"] = 2000
    for _ in range(100):  # Run 100 steps
        out = electrolyzer.step(step_inputs)
    H2_output_2000 = out["electrolyzer"]["H2_output"]

    test_h_dict = copy.deepcopy(h_dict_electrolyzer)
    electrolyzer = ElectrolyzerPlant(test_h_dict, "electrolyzer")
    step_inputs["electrolyzer"]["power_setpoint"] = 3000
    for _ in range(100):  # Run 100 steps
        out = electrolyzer.step(step_inputs)
    H2_output_3000 = out["electrolyzer"]["H2_output"]
    assert H2_output_3000 > H2_output_2000

    test_h_dict = copy.deepcopy(h_dict_electrolyzer)
    electrolyzer = ElectrolyzerPlant(test_h_dict, "electrolyzer")
    step_inputs["electrolyzer"]["power_setpoint"] = 4000
    for _ in range(100):  # Run 100 steps
        out = electrolyzer.step(step_inputs)
    H2_output_4000 = out["electrolyzer"]["H2_output"]
    assert H2_output_4000 > H2_output_3000

    # Without a setpoint only local power is used, even with grid import allowed
    test_h_dict = copy.deepcopy(h_dict_electrolyzer)
    electrolyzer = ElectrolyzerPlant(test_h_dict, "electrolyzer")
    del step_inputs["electrolyzer"]["power_setpoint"]
    for _ in range(100):  # Run 100 steps
        out = electrolyzer.step(step_inputs)
    assert out["electrolyzer"]["H2_output"] == H2_output_3000
