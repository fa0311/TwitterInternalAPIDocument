import json
import logging
import re

from tqdm import tqdm

from lib.js_parser.js_parser import *


def get_graphql(parsed_list: JsData) -> list:
    reg_graphql = r"e\.graphQL\({func}\(\),$".format(func=r"([a-zA-Z_$]{1,2})")
    graphql_list = search_js_reg(parsed_list, reg_graphql)
    graphql_output = []

    for graphql in tqdm(graphql_list):
        reg_func = r"{func}=t.n\({arg}\)".format(
            func=re.escape(graphql.data[0]),
            arg=r"([a-zA-Z_$]{1,2})",
        )

        graphql_parent = graphql.parent
        match_func = search_js_reg(graphql_parent, reg_func)
        while match_func == []:
            graphql_parent = graphql_parent.parent
            if graphql_parent == None:
                break
            match_func = search_js_reg(graphql_parent, reg_func)

        if match_func == []:
            continue
        reg_func_init = r"{func}=t\({arg}\)".format(
            func=re.escape(match_func[0].data[0]),
            arg=r"([0-9]{1,6})",
        )
        match_func_init = search_js_reg(graphql_parent, reg_func_init)
        if match_func_init == []:
            continue
        n = match_func_init[0].data[0]
        query = json_parser(graphql.after)
        try:
            query = json.loads(query)
        except:
            pass
        graphql_output.append(
            {
                "n": n,
                "func_name": graphql.data[0],
                "func_name_init": match_func[0].data[0],
                "query": query,
            }
        )
    return graphql_output


def marge_exports(parsed_list: list, graphql_output: list) -> list:
    exports_output = []
    exports = search_js(parsed_list, "e.exports=")
    reg_exports = "{comma}{int}:?{var}(=>)?".format(
        comma=",?",
        int="([0-9]{1,6})",
        var=r"\(?([a-z,]*?)\)?",
    )
    for export in exports:
        try:
            n = re.findall(reg_exports, export.parent.before)[0][0]
            data = json.loads(json_parser(export.parent.children[1]))
            if data["metadata"] is not None:
                exports_output.append({"n": n, "exports": data})
        except:
            pass

    # Relay persisted operations: e.exports = {..., kind: "Request", ..., params: {id, metadata, name, operationKind, text}}.
    # metadata is usually a variable (minified), so the fields are read from the text of the params object itself.
    reg_params = r'id:"([\w-]+)",metadata:[^,]*,name:"(\w+)",operationKind:"(query|mutation)"'
    known = {export["exports"]["operationName"] for export in exports_output}
    for params in search_js(parsed_list, ",params:"):
        if type(params.after) is not JsData:
            continue
        text = "".join(child for child in params.after.children if type(child) is str)
        match = re.search(reg_params, text)
        if match is None or match[2] in known:
            continue
        known.add(match[2])
        exports_output.append(
            {
                "n": "",
                "exports": {
                    "queryId": match[1],
                    "operationName": match[2],
                    "operationType": match[3],
                    "metadata": {"featureSwitches": [], "fieldToggles": []},
                },
            }
        )

    for key in range(len(exports_output)):
        for graphql in graphql_output:
            if exports_output[key]["n"] == graphql["n"]:
                exports_output[key].update(graphql)
    return exports_output


def marge_feature_switch(initial_output: dict) -> dict:
    featureSwitches = {}
    for k in initial_output["featureSwitch"].keys():
        if k == "debug":
            for k in initial_output["featureSwitch"]["debug"].keys():
                featureSwitches[k] = initial_output["featureSwitch"]["debug"][k]
        if k == "defaultConfig":
            for k in initial_output["featureSwitch"]["defaultConfig"].keys():
                featureSwitches[k] = initial_output["featureSwitch"]["defaultConfig"][k]
        if k == "user":
            for k in initial_output["featureSwitch"]["user"]["config"].keys():
                featureSwitches[k] = initial_output["featureSwitch"]["user"]["config"][
                    k
                ]
    return featureSwitches


def marge_metadata(graphql_output: list, feature_switch: dict) -> list:
    for i in range(len(graphql_output)):
        graphql_output[i]["exports"]["metadata"]["featureSwitch"] = {}
        for switch in graphql_output[i]["exports"]["metadata"]["featureSwitches"]:
            for k in feature_switch:
                if switch == k:
                    graphql_output[i]["exports"]["metadata"]["featureSwitch"][
                        switch
                    ] = feature_switch[k]
                    break
            else:
                if "config" in feature_switch:
                    for config_k in feature_switch["config"]:
                        if switch == config_k:
                            graphql_output[i]["exports"]["metadata"]["featureSwitch"][
                                switch
                            ] = feature_switch["config"][config_k]
                            break
                    else:
                        logging.warning("NotFoundKey: " + switch)
                else:
                    logging.warning("NotFoundKey: " + switch)
    return graphql_output


def get_freeze_object(parsed_list: list, disable_tqdm=True) -> list:
    reg_freeze_object = r"Object\.freeze\($"
    freeze_object_list = search_js_reg(parsed_list, reg_freeze_object)
    freeze_object_output = []

    for freeze_object in tqdm(freeze_object_list, disable=disable_tqdm):
        if len(freeze_object.after.children) > 0:
            obj = json_parser(freeze_object.after)
            try:
                obj = json.loads(obj)
            except:
                pass
            freeze_object_output.append(obj)
    return freeze_object_output


def get_feature_switches(parsed_list: list) -> list:
    reg_exports = r"e\.exports={var}$".format(var=r"([a-zA-Z]{1,2})")
    exports_list = search_js_reg(parsed_list, reg_exports)
    for exports in exports_list:
        feature_switches = get_freeze_object(exports.parent, disable_tqdm=True)
        if len(feature_switches) > 0:
            return feature_switches[0]


def to_api(graphql_output: list, kwargs: dict) -> dict:
    variable_converter = {
        "!0": True,
        "!1": False,
        "true": True,
        "false": False,
    }
    api_output = {"graphql": {}}

    for graphql in graphql_output:
        features = {}
        exports = graphql["exports"]
        for key in exports["metadata"]["featureSwitches"]:
            switch = exports["metadata"]["featureSwitch"].get(key, None)
            if switch != None:
                features[key] = variable_converter.get(switch["value"])
            else:
                logging.warning("NotFoundKey: " + key)

        api_output["graphql"][exports["operationName"]] = {
            "url": "https://x.com/i/api/graphql/{queryId}/{operationName}".format(
                **exports
            ),
            "queryId": exports["queryId"],
            "method": "POST" if exports["operationType"] == "mutation" else "GET",
            "features": features,
        }

    api_output.update(kwargs)
    return api_output
