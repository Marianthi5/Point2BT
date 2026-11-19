// Load a BT XML with the real BehaviorTree.CPP 4, using stand-in nodes built
// from a node list, and report whether the factory accepts the tree.
//
//   btcpp_check --models nodes.txt [--lib lib.xml]... --xml tree.xml --tree MainTree [--tick]
//               [--serve PORT [--step-ms N] [--hold-ms N]]
//
// nodes.txt: one node per line, "<Action|Condition> <ID> [i:port|o:port|b:port]... [t:ms]"
//
// --serve runs the tree as a dry run: each stand-in action takes t:ms (or --step-ms;
// t:-1 never finishes) and a Groot2 publisher on PORT shows it live, as on the robot.
#include <behaviortree_cpp/bt_factory.h>
#include <behaviortree_cpp/loggers/groot2_publisher.h>

#include <chrono>
#include <fstream>
#include <map>
#include <thread>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

namespace
{
class StubAction : public BT::SyncActionNode
{
public:
  StubAction(const std::string & name, const BT::NodeConfig & cfg) : BT::SyncActionNode(name, cfg) {}
  BT::NodeStatus tick() override { return BT::NodeStatus::SUCCESS; }
};

class StubCondition : public BT::ConditionNode
{
public:
  StubCondition(const std::string & name, const BT::NodeConfig & cfg) : BT::ConditionNode(name, cfg) {}
  BT::NodeStatus tick() override { return BT::NodeStatus::SUCCESS; }
};

class TimedAction : public BT::StatefulActionNode
{
public:
  TimedAction(const std::string & name, const BT::NodeConfig & cfg, int ms)
  : BT::StatefulActionNode(name, cfg), ms_(ms) {}
  BT::NodeStatus onStart() override
  {
    start_ = std::chrono::steady_clock::now();
    return ms_ == 0 ? BT::NodeStatus::SUCCESS : BT::NodeStatus::RUNNING;
  }
  BT::NodeStatus onRunning() override
  {
    if (ms_ < 0) {
      return BT::NodeStatus::RUNNING;
    }
    const auto done = std::chrono::steady_clock::now() - start_ >= std::chrono::milliseconds(ms_);
    return done ? BT::NodeStatus::SUCCESS : BT::NodeStatus::RUNNING;
  }
  void onHalted() override {}

private:
  int ms_;
  std::chrono::steady_clock::time_point start_;
};

int g_step_ms = -2;  // -2: plain instant stubs (no dry run)

int registerStubs(BT::BehaviorTreeFactory & factory, const std::string & path)
{
  std::ifstream in(path);
  if (!in) {
    throw std::runtime_error("cannot open " + path);
  }
  int count = 0;
  std::string line;
  while (std::getline(in, line)) {
    std::istringstream ss(line);
    std::string kind, id, tok;
    if (!(ss >> kind >> id)) {
      continue;
    }
    int ms = g_step_ms;
    BT::TreeNodeManifest m;
    m.registration_ID = id;
    m.type = kind == "Condition" ? BT::NodeType::CONDITION : BT::NodeType::ACTION;
    while (ss >> tok) {
      const std::string name = tok.substr(2);
      if (tok.rfind("t:", 0) == 0) {
        if (g_step_ms != -2) {
          ms = std::stoi(name);
        }
        continue;
      }
      if (tok.rfind("o:", 0) == 0) {
        m.ports.insert(BT::OutputPort(name));
      } else if (tok.rfind("b:", 0) == 0) {
        m.ports.insert(BT::BidirectionalPort(name));
      } else {
        m.ports.insert(BT::InputPort(name));
      }
    }
    if (m.type == BT::NodeType::CONDITION) {
      factory.registerBuilder(m, BT::CreateBuilder<StubCondition>());
    } else if (g_step_ms != -2) {
      factory.registerBuilder(m, [ms](const std::string & name, const BT::NodeConfig & cfg) {
        return std::make_unique<TimedAction>(name, cfg, ms);
      });
    } else {
      factory.registerBuilder(m, BT::CreateBuilder<StubAction>());
    }
    ++count;
  }
  return count;
}
}  // namespace

int main(int argc, char ** argv)
{
  std::string models, xml, tree_id;
  std::vector<std::string> libs;
  bool tick = false;
  int serve = 0, step_ms = 500, hold_ms = 3000;
  for (int i = 1; i < argc; ++i) {
    const std::string a = argv[i];
    auto next = [&]() -> std::string {
      if (i + 1 >= argc) {
        throw std::runtime_error("missing value after " + a);
      }
      return argv[++i];
    };
    if (a == "--models") {
      models = next();
    } else if (a == "--lib") {
      libs.push_back(next());
    } else if (a == "--xml") {
      xml = next();
    } else if (a == "--tree") {
      tree_id = next();
    } else if (a == "--tick") {
      tick = true;
    } else if (a == "--serve") {
      serve = std::stoi(next());
    } else if (a == "--step-ms") {
      step_ms = std::stoi(next());
    } else if (a == "--hold-ms") {
      hold_ms = std::stoi(next());
    } else {
      std::cerr << "unknown argument " << a << "\n";
      return 2;
    }
  }
  if (xml.empty() || tree_id.empty()) {
    std::cerr << "usage: btcpp_check --models nodes.txt [--lib lib.xml]... --xml tree.xml --tree ID [--tick]\n";
    return 2;
  }
  try {
    BT::BehaviorTreeFactory factory;
    if (serve) {
      g_step_ms = step_ms;
    }
    int n = models.empty() ? 0 : registerStubs(factory, models);
    for (const auto & l : libs) {
      factory.registerBehaviorTreeFromFile(l);
    }
    factory.registerBehaviorTreeFromFile(xml);
    auto tree = factory.createTree(tree_id);
    std::size_t nodes = 0;
    tree.applyVisitor([&](BT::TreeNode *) { ++nodes; });
    std::cout << "OK: " << tree_id << " created, " << nodes << " nodes, " << n << " stub types\n";
    if (serve) {
      BT::Groot2Publisher publisher(tree, serve);
      std::cout << "SERVE: " << serve << std::endl;
      std::this_thread::sleep_for(std::chrono::milliseconds(1000));  // time to connect
      auto status = tree.tickWhileRunning(std::chrono::milliseconds(20));
      std::cout << "TICK: " << BT::toStr(status) << std::endl;
      std::this_thread::sleep_for(std::chrono::milliseconds(hold_ms));
    } else if (tick) {
      auto status = tree.tickWhileRunning();
      std::cout << "TICK: " << BT::toStr(status) << "\n";
    }
  } catch (const std::exception & e) {
    std::cout << "FAIL: " << e.what() << "\n";
    return 1;
  }
  return 0;
}
