import Graph from "graphology";
import Sigma from "sigma";
import { createEdgeArrowProgram } from "sigma/rendering";
import forceAtlas2 from "graphology-layout-forceatlas2";
import FA2Layout from "graphology-layout-forceatlas2/worker";
import { createNodeBorderProgram } from "@sigma/node-border";
import { createEdgeCurveProgram } from "@sigma/edge-curve";
window.GraphLib = { Graph, Sigma, forceAtlas2, FA2Layout, createNodeBorderProgram, createEdgeCurveProgram, createEdgeArrowProgram };
